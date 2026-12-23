#!/usr/bin/env python3
"""Headless HTTP provisioning client for TP-Link TL-WA1201 access points.

Supports both TP-Link firmware stacks shipped across TL-WA1201 hardware revisions:
  1. LuCI HTTP API (/cgi-bin/luci/;stok=<token>/...) on TL-WA1201 v1/v2,
     supporting both RSA-password-only and full AES-128-CBC + RSA session signing.
  2. TDDP / MERProxy HTTP API (/?code=<op>&asyn=<0|1>&id=<token>) on TL-WA1201 v3+,
     supporting both plain MERProxy and GDPR AES-128-CBC + RSA transport encryption.

Uses only Python 3 standard library plus python3-cryptography (preinstalled on
Ubuntu/Xubuntu 24.04) with an automatic openssl CLI fallback.
"""

import argparse
import base64
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Dict, List, Optional, Tuple

SO_BINDTODEVICE = getattr(socket, "SO_BINDTODEVICE", 25)

TDDP_DEFAULT_KEY = "RDpbLfCPsJZ7fiv"
TDDP_DEFAULT_DICT = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4r"
    "BL3cD02KZciXTysVXiV8ngg6vL48rPJyAUw0HurW20xqxv9aYb4M9wK1Ae0wlro5"
    "10qXeU07kV57fQMc8L6aLgMLwygtc0F10a0Dg70TOoouyFhdysuRMO51yY5ZlOZZ"
    "LEal1h0t9YQW0Ko7oBwmCAHoic4HYbUyVeU3sfQ1xtXcPcf1aT303wAQhv66qzW"
)

# TDDP HTTP operation codes (MERProxy)
HTTP_INSTRUCT = 0
HTTP_WRITE = 1
HTTP_READ = 2
HTTP_UPLOAD = 3
HTTP_RESET = 5
HTTP_REBOOT = 6
HTTP_AUTH = 7
HTTP_CHGPWD = 10
HTTP_CHGMODE = 13
HTTP_OP_GDPRCFG = 16

# TDDP DataBlock IDs
DEVICE_DATA_ID = 0
SYSTEM_DATA_ID = 1
LAN_DATA_ID = 4
DHCPS_DATA_ID = 8
WLAN_BASIC_DATA_ID = 32
MBSSID_MAIN_DATA_ID = 33
SMART_CONNECT_DATA_ID = 54
WIRELESS_PORTAL_DATA_ID = 114

SYSTEM_MODE_AP = "2"
WLAN_MODE_11AC_MIXED_5G = "104"
SEC_TYPE_WPA2_PSK_AES = "2"

ALLOWED_NON_DFS_5G_CHANNELS = {36, 40, 44, 48, 149, 153, 157, 161, 165}


class WapError(RuntimeError):
    """Raised when an HTTP/API operation against the WAP fails."""


class WapAuthError(WapError):
    """Raised when authentication with the WAP fails."""


def rsa_pkcs1_v15_encrypt(plaintext: str, n_hex: str, e_hex: str) -> str:
    """Encrypt UTF-8 text with RSA PKCS#1 v1.5 type-2 random padding."""
    clean_n = n_hex.strip()
    n_int = int(clean_n, 16)
    e_int = int(e_hex.strip(), 16)
    key_bytes = (n_int.bit_length() + 7) // 8
    msg = plaintext.encode("utf-8")
    if len(msg) + 11 > key_bytes:
        raise ValueError(f"Message too long ({len(msg)}B) for {key_bytes}B RSA key")
    pad_len = key_bytes - len(msg) - 3
    pad = bytearray()
    while len(pad) < pad_len:
        b = os.urandom(pad_len - len(pad))
        pad.extend(x for x in b if x != 0)
    block = bytes([0x00, 0x02]) + bytes(pad[:pad_len]) + b"\x00" + msg
    m_int = int.from_bytes(block, "big")
    c_int = pow(m_int, e_int, n_int)
    hex_len = len(clean_n) if len(clean_n) % 2 == 0 else key_bytes * 2
    return format(c_int, "x").zfill(hex_len)


def pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    pad_len = block_size - (len(data) % block_size)
    return data + bytes([pad_len] * pad_len)


def pkcs7_unpad(data: bytes, block_size: int = 16) -> bytes:
    if not data or len(data) % block_size != 0:
        raise ValueError("Invalid AES block length")
    pad_len = data[-1]
    if pad_len < 1 or pad_len > block_size or data[-pad_len:] != bytes([pad_len] * pad_len):
        raise ValueError("Invalid PKCS#7 padding")
    return data[:-pad_len]


def aes128_cbc_encrypt_b64(plaintext: str, key_ascii: str, iv_ascii: str) -> str:
    key_b = key_ascii.encode("utf-8")
    iv_b = iv_ascii.encode("utf-8")
    padded = pkcs7_pad(plaintext.encode("utf-8"), 16)
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        enc = Cipher(algorithms.AES(key_b), modes.CBC(iv_b)).encryptor()
        ct = enc.update(padded) + enc.finalize()
    except ImportError:
        proc = subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-128-cbc",
                "-e",
                "-nopad",
                "-K",
                key_b.hex(),
                "-iv",
                iv_b.hex(),
            ],
            input=padded,
            capture_output=True,
            check=True,
        )
        ct = proc.stdout
    return base64.b64encode(ct).decode("ascii")


def aes128_cbc_decrypt_b64(cipher_b64: str, key_ascii: str, iv_ascii: str) -> str:
    key_b = key_ascii.encode("utf-8")
    iv_b = iv_ascii.encode("utf-8")
    ct = base64.b64decode(cipher_b64.strip())
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        dec = Cipher(algorithms.AES(key_b), modes.CBC(iv_b)).decryptor()
        pt = dec.update(ct) + dec.finalize()
    except ImportError:
        proc = subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-128-cbc",
                "-d",
                "-nopad",
                "-K",
                key_b.hex(),
                "-iv",
                iv_b.hex(),
            ],
            input=ct,
            capture_output=True,
            check=True,
        )
        pt = proc.stdout
    return pkcs7_unpad(pt, 16).decode("utf-8")


def tddp_security_encode(
    password: str,
    short_key: str = TDDP_DEFAULT_KEY,
    dictionary: str = TDDP_DEFAULT_DICT,
) -> str:
    """TP-Link MERProxy/TDDP XOR-dictionary encoding ($.su.encrypt)."""
    out: List[str] = []
    len_p = len(password)
    len_k = len(short_key)
    len_d = len(dictionary)
    total = max(len_p, len_k)
    for idx in range(total):
        cp = 187 if idx >= len_p else ord(password[idx])
        ck = 187 if idx >= len_k else ord(short_key[idx])
        out.append(dictionary[(cp ^ ck) % len_d])
    return "".join(out)


class BoundHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection optionally bound to a specific Linux network interface."""

    def __init__(
        self,
        host: str,
        port: int = 80,
        timeout: float = 10.0,
        interface: Optional[str] = None,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout)
        self._interface = interface

    def connect(self) -> None:
        err: Optional[Exception] = None
        for res in socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM):
            af, socktype, proto, _, sa = res
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                sock.settimeout(self.timeout)
                if self._interface and os.geteuid() == 0:
                    sock.setsockopt(
                        socket.SOL_SOCKET,
                        SO_BINDTODEVICE,
                        self._interface.encode("utf-8") + b"\x00",
                    )
                sock.connect(sa)
                self.sock = sock
                return
            except OSError as exc:
                err = exc
                if sock is not None:
                    sock.close()
        raise WapError(f"Connection to {self.host}:{self.port} failed: {err}")


class HttpTransport:
    """Minimal HTTP/1.1 client with cookie jar and optional SO_BINDTODEVICE."""

    def __init__(self, host: str, port: int = 80, interface: Optional[str] = None) -> None:
        self.host = host
        self.port = port
        self.interface = interface
        self.cookies: Dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = 10.0,
    ) -> Tuple[int, Dict[str, str], bytes]:
        hdrs: Dict[str, str] = {
            "Host": self.host if self.port == 80 else f"{self.host}:{self.port}",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HallspeakKit/1.0",
            "Accept": "*/*",
            "Origin": f"http://{self.host}",
            "Referer": f"http://{self.host}/",
            "Connection": "close",
        }
        if self.cookies:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if headers:
            hdrs.update(headers)
        if body is not None and "Content-Length" not in hdrs:
            hdrs["Content-Length"] = str(len(body))

        conn = BoundHTTPConnection(
            host=self.host, port=self.port, timeout=timeout, interface=self.interface
        )
        try:
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers: Dict[str, str] = {}
            for k, v in resp.getheaders():
                lk = k.lower()
                resp_headers[lk] = v
                if lk == "set-cookie":
                    cookie_pair = v.split(";", 1)[0].strip()
                    if "=" in cookie_pair:
                        ck, cv = cookie_pair.split("=", 1)
                        self.cookies[ck.strip()] = cv.strip()
            return resp.status, resp_headers, raw
        except (OSError, http.client.HTTPException) as exc:
            raise WapError(f"HTTP {method} {path} on {self.host} failed: {exc}") from exc
        finally:
            conn.close()


def parse_version_metadata(hw_ver: str, fw_ver: str, special_id_raw: str = "") -> Dict[str, str]:
    """Extract hardware major version, region code (EU/US), and 8-digit build date."""
    hw_major = ""
    m_hw = re.search(r"\bv(\d+)", hw_ver, re.IGNORECASE)
    if m_hw:
        hw_major = m_hw.group(1)

    spec = special_id_raw.strip().upper()[:4]
    if not spec:
        m_sp = re.search(r"\(([0-9A-Fa-f]{4})\)", fw_ver)
        if m_sp:
            spec = m_sp.group(1).upper()

    region = ""
    if spec == "4555":
        region = "EU"
    elif spec == "5553":
        region = "US"

    build_date = ""
    m_b8 = re.search(r"Build\s+(20\d{6})\b", fw_ver, re.IGNORECASE)
    if m_b8:
        build_date = m_b8.group(1)
    else:
        m_b6 = re.search(r"Build\s+(\d{6})\b", fw_ver, re.IGNORECASE)
        if m_b6:
            build_date = "20" + m_b6.group(1)

    return {
        "hw_major": hw_major,
        "special_id": spec,
        "region": region,
        "build_date": build_date,
    }


def build_multipart_body(
    fields: Dict[str, str], file_field: str, filename: str, file_bytes: bytes
) -> Tuple[str, bytes]:
    boundary = f"----HallspeakFormBoundary{secrets.token_hex(12)}"
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(f"--{boundary}\r\n".encode("ascii"))
        out.write(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode("utf-8"))
        out.write(v.encode("utf-8") + b"\r\n")
    out.write(f"--{boundary}\r\n".encode("ascii"))
    out.write(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode(
            "utf-8"
        )
    )
    out.write(b"Content-Type: application/octet-stream\r\n\r\n")
    out.write(file_bytes + b"\r\n")
    out.write(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", out.getvalue()


class LuciWapBackend:
    """TP-Link OpenWrt/LuCI backend (/cgi-bin/luci/;stok=<stok>/...)."""

    protocol_name = "luci"

    def __init__(self, http_client: HttpTransport) -> None:
        self.http = http_client
        self.stok: str = ""
        self.aes_mode: bool = False
        self.aes_key: str = ""
        self.aes_iv: str = ""
        self.sign_n: str = ""
        self.sign_e: str = ""
        self.seq: int = 0
        self.pwd_n: str = ""
        self.pwd_e: str = ""
        self.md5_hash: str = ""
        self.logged_in: bool = False

    def _raw_form_post(self, subpath: str, form_body: str, timeout: float = 10.0) -> Dict[str, Any]:
        url = f"/cgi-bin/luci/;stok={self.stok}/{subpath.lstrip('/')}"
        status, _, raw = self.http.request(
            "POST",
            url,
            body=form_body.encode("utf-8"),
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"http://{self.http.host}/webpages/index.html",
            },
            timeout=timeout,
        )
        if status >= 400:
            raise WapError(f"LuCI HTTP {status} on {subpath}")
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise WapError(f"Invalid JSON from LuCI {subpath}: {raw[:160]!r}") from exc

    def _sign_payload(self, encrypted_len: int, include_aes_key: bool) -> str:
        if include_aes_key:
            sig_plain = f"k={self.aes_key}&i={self.aes_iv}&h={self.md5_hash}&s={self.seq + encrypted_len}"
        else:
            sig_plain = f"h={self.md5_hash}&s={self.seq + encrypted_len}"
        mod_bytes = (int(self.sign_n, 16).bit_length() + 7) // 8
        chunk_len = max(16, mod_bytes - 11)
        parts: List[str] = []
        for idx in range(0, len(sig_plain), chunk_len):
            parts.append(
                rsa_pkcs1_v15_encrypt(sig_plain[idx : idx + chunk_len], self.sign_n, self.sign_e)
            )
        return "".join(parts)

    def _api_call(
        self,
        subpath: str,
        params: List[Tuple[str, str]],
        include_aes_key: bool = False,
        timeout: float = 12.0,
    ) -> Dict[str, Any]:
        plain = urllib.parse.urlencode(params)
        if not self.aes_mode:
            return self._raw_form_post(subpath, plain, timeout=timeout)

        enc_data = aes128_cbc_encrypt_b64(plain, self.aes_key, self.aes_iv)
        sign = self._sign_payload(len(enc_data), include_aes_key=include_aes_key)
        outer_body = urllib.parse.urlencode([("sign", sign), ("data", enc_data)])
        outer = self._raw_form_post(subpath, outer_body, timeout=timeout)
        if isinstance(outer.get("data"), str) and "success" not in outer:
            dec = aes128_cbc_decrypt_b64(outer["data"], self.aes_key, self.aes_iv)
            return json.loads(dec)
        return outer

    def probe(self) -> Optional[Dict[str, Any]]:
        try:
            res = self._raw_form_post("login?form=check_factory_default", "operation=read", timeout=3.0)
        except WapError:
            return None
        if not isinstance(res, dict) or "success" not in res:
            return None
        data = res.get("data") or {}
        if not isinstance(data, dict) or "is_default" not in data:
            return None
        is_def = bool(data.get("is_default"))
        return {
            "reachable": True,
            "protocol": "luci",
            "state": "uninitialized" if is_def else "initialized",
        }

    def _negotiate_keys(self, password: str) -> None:
        self.stok = ""
        self.http.cookies.clear()
        self.logged_in = False
        self.aes_mode = False

        # Probe whether full AES+RSA request encryption (form=auth) is active
        try:
            auth_res = self._raw_form_post("login?form=auth", "operation=read", timeout=4.0)
        except WapError:
            auth_res = {}
        auth_data = auth_res.get("data") if isinstance(auth_res, dict) else None
        if (
            isinstance(auth_res, dict)
            and auth_res.get("success") is True
            and isinstance(auth_data, dict)
            and isinstance(auth_data.get("key"), list)
            and len(auth_data["key"]) >= 2
            and auth_data.get("seq") is not None
        ):
            self.aes_mode = True
            self.sign_n, self.sign_e = str(auth_data["key"][0]), str(auth_data["key"][1])
            self.seq = int(auth_data["seq"])
            self.aes_key = "".join(str(secrets.randbelow(10)) for _ in range(16))
            self.aes_iv = "".join(str(secrets.randbelow(10)) for _ in range(16))
            self.md5_hash = hashlib.md5(("admin" + password).encode("utf-8")).hexdigest()

        # Fetch password RSA public key from form=keys or fallback form=login
        pwd_key: Optional[List[str]] = None
        for form_name in ("keys", "login"):
            try:
                kres = self._raw_form_post(f"login?form={form_name}", "operation=read", timeout=4.0)
                kdata = kres.get("data") if isinstance(kres, dict) else None
                if isinstance(kdata, dict) and isinstance(kdata.get("password"), list):
                    pwd_key = [str(kdata["password"][0]), str(kdata["password"][1])]
                    break
            except WapError:
                continue
        if not pwd_key or not pwd_key[0] or not pwd_key[1]:
            raise WapError("Failed to read RSA public key from LuCI login endpoint")
        self.pwd_n, self.pwd_e = pwd_key[0], pwd_key[1]

    def init_password(self, new_password: str) -> None:
        self._negotiate_keys(new_password)
        enc_pwd = rsa_pkcs1_v15_encrypt(new_password, self.pwd_n, self.pwd_e)
        res = self._api_call(
            "login?form=initial_login",
            [("operation", "login"), ("password", enc_pwd), ("confirm", "true")],
            include_aes_key=self.aes_mode,
        )
        if not res.get("success"):
            raise WapAuthError(f"LuCI initial_login failed: {res}")
        stok = (res.get("data") or {}).get("stok", "")
        if stok:
            self.stok = str(stok)
            self.logged_in = True
        # Re-establish clean authenticated session
        self.login(new_password)

    def login(self, password: str) -> None:
        self._negotiate_keys(password)
        enc_pwd = rsa_pkcs1_v15_encrypt(password, self.pwd_n, self.pwd_e)
        res = self._api_call(
            "login?form=login",
            [("operation", "login"), ("password", enc_pwd), ("confirm", "true")],
            include_aes_key=self.aes_mode,
        )
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        stok = data.get("stok", "") if isinstance(data, dict) else ""
        if not res.get("success") or not stok:
            err_code = res.get("errorcode") or (data.get("failureCount") if isinstance(data, dict) else "")
            raise WapAuthError(f"LuCI login failed (wrong password or locked out): {err_code or res}")
        self.stok = str(stok)
        self.logged_in = True

    def _read_form(self, path: str) -> Dict[str, Any]:
        res = self._api_call(path, [("operation", "read")])
        if not res.get("success"):
            raise WapError(f"LuCI read {path} failed: {res}")
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    def _write_form(self, path: str, fields: Dict[str, Any], timeout: float = 15.0) -> Dict[str, Any]:
        params: List[Tuple[str, str]] = [("operation", "write")]
        for k, v in fields.items():
            if v is not None:
                params.append((k, str(v)))
        res = self._api_call(path, params, timeout=timeout)
        if not res.get("success"):
            raise WapError(f"LuCI write {path} failed: {res}")
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    def get_info(self) -> Dict[str, Any]:
        fw = self._read_form("admin/firmware?form=upgrade")
        sysmode = self._read_form("admin/system?form=sysmode")
        lan = self._read_form("admin/network?form=lan_ipv4")
        w2 = self._read_form("admin/wireless?form=wireless_2g")
        w5 = self._read_form("admin/wireless?form=wireless_5g")
        sp5 = self._read_form("admin/wireless?form=syspara_5g")
        wps = self._read_form("admin/wireless?form=syspara_wps")
        try:
            portal = self._read_form("admin/portal?form=portal")
        except WapError:
            portal = {}
        try:
            dhcps = self._read_form("admin/dhcps?form=setting")
        except WapError:
            dhcps = {}

        hw_ver = str(fw.get("hardware_version", ""))
        fw_ver = str(fw.get("firmware_version", ""))
        meta = parse_version_metadata(hw_ver, fw_ver)

        def pick(d: Dict[str, Any], prefix: str, key: str) -> Any:
            return d.get(key, d.get(f"{prefix}_{key}", ""))

        return {
            "protocol": "luci",
            "aes_mode": self.aes_mode,
            "hardware_version": hw_ver,
            "firmware_version": fw_ver,
            **meta,
            "mode": str(sysmode.get("mode", "")),
            "lan_type": str(lan.get("lan_type", "")),
            "lan_ip": str(lan.get("ipaddr", "")),
            "lan_mask": str(lan.get("mask_type", "")),
            "lan_gw": str(lan.get("lan_gw", "")),
            "dhcp_enable": str(dhcps.get("enable", "")),
            "wifi_2g_enable": str(pick(w2, "wireless_2g", "enable")),
            "wifi_5g_enable": str(pick(w5, "wireless_5g", "enable")),
            "ssid_5g": str(pick(w5, "wireless_5g", "ssid")),
            "hidden_5g": str(pick(w5, "wireless_5g", "hidden")),
            "encryption_5g": str(pick(w5, "wireless_5g", "encryption")),
            "psk_version_5g": str(pick(w5, "wireless_5g", "psk_version")),
            "psk_cipher_5g": str(pick(w5, "wireless_5g", "psk_cipher")),
            "psk_key_5g": str(pick(w5, "wireless_5g", "psk_key")),
            "hwmode_5g": str(pick(w5, "wireless_5g", "hwmode")),
            "htmode_5g": str(pick(w5, "wireless_5g", "htmode")),
            "channel_5g": str(pick(w5, "wireless_5g", "channel")),
            "txpower_5g": str(pick(w5, "wireless_5g", "txpower")),
            "wmm_5g": str(sp5.get("wmm", "")),
            "shortgi_5g": str(sp5.get("shortgi", "")),
            "isolate_5g": str(sp5.get("isolate", "")),
            "wps_enable": str(wps.get("wps", "")),
            "portal_enable": str(portal.get("enable_portal", "off")),
        }

    def factory_reset(self) -> None:
        try:
            res = self._api_call("admin/firmware?form=config", [("operation", "factory")], timeout=10.0)
            if isinstance(res, dict) and res.get("success") is False:
                raise WapError(f"LuCI factory reset rejected: {res}")
        except WapError as exc:
            # Connection drop during immediate reboot is normal on some builds
            if "failed:" not in str(exc) and "timed out" not in str(exc).lower():
                raise

    def flash_firmware(self, bin_path: str) -> None:
        with open(bin_path, "rb") as fp:
            file_bytes = fp.read()
        ctype, body = build_multipart_body(
            {"operation": "firmware"}, "image", os.path.basename(bin_path), file_bytes
        )
        url = f"/cgi-bin/luci/;stok={self.stok}/admin/firmware?form=upgrade"
        status, _, raw = self.http.request(
            "POST",
            url,
            body=body,
            headers={
                "Content-Type": ctype,
                "Referer": f"http://{self.http.host}/webpages/index.html",
            },
            timeout=60.0,
        )
        if status >= 400:
            raise WapError(f"Firmware upload failed with HTTP {status}")
        txt = raw.decode("utf-8", errors="replace").strip()
        # Extract JSON inside <textarea>...</textarea> or raw JSON
        m_ta = re.search(r"<textarea[^>]*>([\s\S]*?)</textarea>", txt, re.IGNORECASE)
        if m_ta:
            txt = m_ta.group(1).strip()
        if txt:
            res = json.loads(txt)
            if isinstance(res.get("data"), str) and "success" not in res and self.aes_mode:
                res = json.loads(aes128_cbc_decrypt_b64(res["data"], self.aes_key, self.aes_iv))
            if not res.get("success"):
                raise WapError(f"WAP rejected firmware image (nvrammanager check failed): {res}")

        # Trigger checklast -> /sbin/sysupgrade /tmp/firmware.bin
        try:
            chk = self._api_call(
                "admin/firmware?form=upgrade", [("operation", "checklast")], timeout=15.0
            )
            if isinstance(chk, dict) and chk.get("success") is False:
                err = str(chk.get("errorcode", ""))
                if err and err != "permission denied":
                    raise WapError(f"LuCI checklast reported error: {chk}")
        except WapError:
            pass

    def configure(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        sysmode = self._read_form("admin/system?form=sysmode")
        if str(sysmode.get("mode", "")).lower() != "ap":
            try:
                self._write_form("admin/system?form=change_ip", {"mode": "ap"}, timeout=8.0)
            except WapError:
                pass
            try:
                self._write_form("admin/system?form=sysmode", {"mode": "ap"}, timeout=20.0)
            except WapError:
                pass
            return {"mode_switched": True}

        # 1. Region & Smart Connect capability check
        reg = self._read_form("admin/wireless?form=region")
        cap = reg.get("capability") if isinstance(reg.get("capability"), dict) else {}
        if str(reg.get("support_smart_connect", "")).lower() == "yes":
            try:
                sc = self._read_form("admin/wireless?form=smart_connect")
                if str(sc.get("smart_enable", "")).lower() == "on":
                    self._write_form("admin/wireless?form=smart_connect", {"smart_enable": "off"})
            except WapError:
                pass

        # Validate 5 GHz channel availability if capability list is populated
        chan_str = str(cfg["channel"])
        avail_5g = [str(c) for c in (cap.get("channel_5g") or [])]
        if avail_5g and chan_str not in avail_5g:
            non_dfs_avail = [c for c in avail_5g if c.isdigit() and int(c) in ALLOWED_NON_DFS_5G_CHANNELS]
            raise WapError(
                f"5 GHz channel {chan_str} not available in WAP region "
                f"(non-DFS available: {non_dfs_avail or avail_5g})"
            )

        # 2. Disable Guest Wi-Fi (2.4 GHz & 5 GHz)
        for gform in ("guest_2g", "guest_5g"):
            try:
                gd = self._read_form(f"admin/wireless?form={gform}")
                if str(gd.get("enable", "")).lower() == "on":
                    payload = {k: v for k, v in gd.items() if not isinstance(v, (dict, list))}
                    payload["enable"] = "off"
                    self._write_form(f"admin/wireless?form={gform}", payload)
            except WapError:
                pass

        # 3. Disable Captive Portal
        try:
            portal = self._read_form("admin/portal?form=portal")
            if str(portal.get("enable_portal", "")).lower() == "on":
                p_out = {k: v for k, v in portal.items() if not isinstance(v, (dict, list))}
                p_out["enable_portal"] = "off"
                self._write_form("admin/portal?form=portal", p_out)
        except WapError:
            pass

        # 4. Disable WPS and Router PIN
        try:
            wps = self._read_form("admin/wireless?form=syspara_wps")
            if str(wps.get("wps", "")).lower() != "off":
                self._write_form("admin/wireless?form=syspara_wps", {"wps": "off"})
        except WapError:
            pass
        try:
            wpin = self._read_form("admin/wireless?form=wps_pin")
            if str(wpin.get("wps_label", "")).lower() == "on":
                self._write_form(
                    "admin/wireless?form=wps_pin",
                    {"wps_label": "off", "wps_pin": wpin.get("wps_pin", "")},
                )
        except WapError:
            pass

        # 5. Disable 2.4 GHz radio completely
        w2 = self._read_form("admin/wireless?form=wireless_2g")
        pref2 = "wireless_2g_" if "wireless_2g_enable" in w2 else ""
        w2_out: Dict[str, Any] = {}
        for key in (
            "enable",
            "ssid",
            "hidden",
            "encryption",
            "psk_version",
            "psk_cipher",
            "psk_key",
            "hwmode",
            "htmode",
            "channel",
            "txpower",
        ):
            fk = f"{pref2}{key}"
            if fk in w2 and not isinstance(w2[fk], (dict, list)):
                w2_out[fk] = w2[fk]
        w2_out[f"{pref2}enable"] = "off"
        w2_out["disabled_all"] = "on"
        self._write_form("admin/wireless?form=wireless_2g", w2_out, timeout=20.0)

        # 6. Configure 5 GHz radio (WPA2-PSK / AES, non-DFS channel, 40 MHz, High power)
        w5 = self._read_form("admin/wireless?form=wireless_5g")
        pref5 = "wireless_5g_" if "wireless_5g_enable" in w5 else ""
        hwmodes_5g = [str(m) for m in (cap.get("hwmode_5g") or [])]
        cur_hwmode = str(w5.get(f"{pref5}hwmode", "anac_5") or "anac_5")
        chosen_hwmode = "anac_5" if (not hwmodes_5g or "anac_5" in hwmodes_5g) else cur_hwmode

        tx_map = {"high": "high", "middle": "middle", "medium": "middle", "low": "low"}
        txpower = tx_map.get(str(cfg["txpower"]).lower(), "high")

        w5_out: Dict[str, Any] = {
            f"{pref5}enable": "on",
            "disabled_all": "off",
            f"{pref5}ssid": cfg["ssid"],
            f"{pref5}hidden": "off",
            f"{pref5}encryption": "psk",
            f"{pref5}psk_version": "rsn",
            f"{pref5}psk_cipher": "aes",
            f"{pref5}psk_key": cfg["wifi_password"],
            f"{pref5}hwmode": chosen_hwmode,
            f"{pref5}htmode": str(cfg["htmode"]),
            f"{pref5}channel": chan_str,
            f"{pref5}txpower": txpower,
        }
        self._write_form("admin/wireless?form=wireless_5g", w5_out, timeout=20.0)

        # 7. Configure 5 GHz Advanced / System Parameters (WMM, Short GI, AP Isolation, WDS off)
        sp5 = self._read_form("admin/wireless?form=syspara_5g")
        sp5_out: Dict[str, Any] = {
            "beacon_int": sp5.get("beacon_int", "100"),
            "rts": sp5.get("rts", "2346"),
            "frag": sp5.get("frag", "2346"),
            "dtim_period": sp5.get("dtim_period", "1"),
            "wpa_group_rekey": sp5.get("wpa_group_rekey", "0"),
            "wmm": "on",
            "shortgi": "on",
            "isolate": "on" if cfg["isolate"] else "off",
            "enable": "off",
        }
        self._write_form("admin/wireless?form=syspara_5g", sp5_out, timeout=15.0)

        # 8. Explicitly disable internal DHCP server (prevents Smart IP rogue DHCP races)
        try:
            dhcps = self._read_form("admin/dhcps?form=setting")
            if str(dhcps.get("enable", "")).lower() != "off":
                d_out = {
                    "enable": "off",
                    "ipaddr_start": dhcps.get("ipaddr_start", "192.168.0.100"),
                    "ipaddr_end": dhcps.get("ipaddr_end", "192.168.0.199"),
                    "leasetime": dhcps.get("leasetime", "120"),
                    "gateway": dhcps.get("gateway", ""),
                    "domain": dhcps.get("domain", ""),
                    "pri_dns": dhcps.get("pri_dns", ""),
                    "snd_dns": dhcps.get("snd_dns", ""),
                }
                self._write_form("admin/dhcps?form=setting", d_out, timeout=12.0)
        except WapError:
            pass

        if cfg.get("skip_lan"):
            return {"mode_switched": False, "ip_changed": False}

        # 9. Apply Static LAN IPv4 last
        lan = self._read_form("admin/network?form=lan_ipv4")
        cur_ip = str(lan.get("ipaddr", ""))
        cur_type = str(lan.get("lan_type", ""))
        cur_mask = str(lan.get("mask_type", ""))
        cur_gw = str(lan.get("lan_gw", ""))
        want_ip = str(cfg["lan_ip"])
        want_mask = str(cfg["lan_mask"])
        want_gw = str(cfg["lan_gw"])

        if (
            cur_type == "static"
            and cur_ip == want_ip
            and cur_mask == want_mask
            and cur_gw == want_gw
        ):
            return {"mode_switched": False, "ip_changed": False}

        lan_out: Dict[str, Any] = {
            "lan_type": "static",
            "ipaddr": want_ip,
            "mask_type": want_mask,
            "custom_value": want_mask,
            "lan_gw": want_gw,
        }
        if "igmp" in lan:
            lan_out["igmp"] = lan["igmp"]
        try:
            self._write_form("admin/network?form=lan_ipv4", lan_out, timeout=8.0)
        except WapError:
            # Expected when the WAP moves its LAN interface off the setup subnet mid-response
            pass
        return {"mode_switched": False, "ip_changed": cur_ip != want_ip}


class TddpWapBackend:
    """TP-Link MERProxy / TDDP HTTP backend (/?code=<op>&asyn=<0|1>&id=<token>)."""

    protocol_name = "tddp"

    def __init__(self, http_client: HttpTransport) -> None:
        self.http = http_client
        self.session_id: str = ""
        self.gdpr: bool = False
        self.rsa_n: str = ""
        self.rsa_e: str = ""
        self.seq: int = 0
        self.aes_key: str = ""
        self.aes_iv: str = ""

    def _split_code_and_body(self, text: str) -> Tuple[Optional[int], str]:
        m = re.search(r"\r\n|\r|\n", text)
        if not m:
            if text.isdigit() and len(text) > 0:
                return int(text), ""
            return None, text
        first = text[: m.start()]
        rest = text[m.end() :]
        if not first or not first.isdigit():
            return None, text
        return int(first), rest

    def _url(self, code: int, asyn: int, extra_query: str = "", include_id: bool = True) -> str:
        q = f"/?code={code}&asyn={asyn}"
        if extra_query:
            q += f"&{extra_query.lstrip('&')}"
        if include_id and self.session_id:
            q += f"&id={urllib.parse.quote(self.session_id, safe='')}"
        return q

    def _tddp_post(
        self,
        code: int,
        asyn: int,
        data: str = "",
        extra_query: str = "",
        include_id: bool = True,
        use_gdpr: Optional[bool] = None,
        timeout: float = 12.0,
    ) -> Tuple[int, Optional[int], str]:
        encrypt = self.gdpr if use_gdpr is None else use_gdpr
        payload = data
        if encrypt:
            enc_b64 = aes128_cbc_encrypt_b64(data, self.aes_key, self.aes_iv)
            sig_raw = f"k={self.aes_key}&i={self.aes_iv}&s={self.seq + len(enc_b64)}"
            sig_parts: List[str] = []
            for idx in range(0, len(sig_raw), 53):
                sig_parts.append(rsa_pkcs1_v15_encrypt(sig_raw[idx : idx + 53], self.rsa_n, self.rsa_e))
            payload = f"sign={''.join(sig_parts)}\r\ndata={enc_b64}"

        status, _, raw = self.http.request(
            "POST",
            self._url(code, asyn, extra_query=extra_query, include_id=include_id),
            body=payload.encode("utf-8"),
            headers={"Content-Type": "text/plain;charset=UTF-8"},
            timeout=timeout,
        )
        txt = raw.decode("utf-8", errors="replace")
        if encrypt and txt.strip():
            try:
                txt = aes128_cbc_decrypt_b64(txt.strip(), self.aes_key, self.aes_iv)
            except Exception:
                pass
        err_code, body = self._split_code_and_body(txt)
        return status, err_code, body

    @staticmethod
    def parse_blocks(body: str) -> Dict[str, Dict[str, Any]]:
        blocks: Dict[str, Dict[str, Any]] = {}
        cur_key: Optional[str] = None
        for raw_line in body.splitlines():
            line = raw_line.strip("\r\n")
            if not line or line.startswith("#"):
                continue
            parts = re.split(r"[ \t]+", line, maxsplit=1)
            if len(parts) < 2:
                continue
            name, val = parts[0], parts[1]
            if name == "id":
                cur_key = val.strip()
                blocks.setdefault(cur_key, {})
                continue
            if cur_key is None:
                continue
            # Check indexed array element: "<field> <idx> <val>"
            idx_match = re.match(r"^(\d+)[ \t]+(.*)$", val)
            if idx_match and name in ("dns", "mac"):
                arr = blocks[cur_key].setdefault(name, {})
                if isinstance(arr, dict):
                    arr[int(idx_match.group(1))] = urllib.parse.unquote(idx_match.group(2))
            else:
                blocks[cur_key][name] = urllib.parse.unquote(val)
        return blocks

    @staticmethod
    def serialize_blocks(blocks: List[Tuple[str, Dict[str, Any]]]) -> str:
        lines: List[str] = []
        for block_id, kv in blocks:
            lines.append(f"id {block_id}")
            for k, v in kv.items():
                if isinstance(v, list):
                    for idx, item in enumerate(v):
                        lines.append(f"{k} {idx} {urllib.parse.quote(str(item), safe='')}")
                else:
                    lines.append(f"{k} {urllib.parse.quote(str(v), safe='')}")
        return "\r\n".join(lines) + "\r\n"

    def _get_auth_challenge(self) -> List[str]:
        _, _, body = self._tddp_post(
            HTTP_READ, 1, data="", include_id=False, use_gdpr=False, timeout=4.0
        )
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        return lines

    def probe(self) -> Optional[Dict[str, Any]]:
        try:
            status, err_code, body = self._tddp_post(
                HTTP_AUTH, 1, data="", include_id=False, use_gdpr=False, timeout=3.0
            )
        except WapError:
            return None
        if err_code is None and status not in (200, 401):
            return None

        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        if not lines and err_code != 0:
            lines = self._get_auth_challenge()

        # On MERProxy: err_code == 0 without token OR authInfo[0] == "5" (HTTP_CLIENT_INVALID)
        # means no admin password has been set yet (localPwdRecovery OOBE screen).
        is_uninit = (err_code == 0 and status == 200) or (len(lines) >= 1 and lines[0] == "5")
        if not is_uninit and len(lines) < 3:
            return None

        info: Dict[str, Any] = {
            "reachable": True,
            "protocol": "tddp",
            "state": "uninitialized" if is_uninit else "initialized",
        }
        # Attempt unauthenticated DEVICE_DATA_ID (0|1,0,0) read (reAuth:false, gdpr:false)
        try:
            _, derr, dbody = self._tddp_post(
                HTTP_READ, 1, data="0|1,0,0", include_id=False, use_gdpr=False, timeout=3.0
            )
            if derr == 0:
                dev = self.parse_blocks(dbody).get("0|1,0,0", {})
                if dev.get("hardVer"):
                    info["hardware_version"] = dev.get("hardVer", "")
                    info["firmware_version"] = dev.get("softVer", "")
        except WapError:
            pass
        return info

    def _setup_gdpr_before_login(self) -> bool:
        _, err, _ = self._tddp_post(
            HTTP_OP_GDPRCFG, 0, data="enable", include_id=False, use_gdpr=False, timeout=4.0
        )
        if err != 0:
            self.gdpr = False
            return False
        _, gerr, gbody = self._tddp_post(
            HTTP_OP_GDPRCFG, 0, data="get", include_id=False, use_gdpr=False, timeout=4.0
        )
        parts = [ln.strip() for ln in gbody.splitlines() if ln.strip()]
        if gerr != 0 or len(parts) < 3:
            self.gdpr = False
            return False
        self.rsa_e, self.rsa_n, self.seq = parts[0], parts[1], int(parts[2])
        self.aes_key = "".join(str(secrets.randbelow(10)) for _ in range(16))
        self.aes_iv = "".join(str(secrets.randbelow(10)) for _ in range(16))
        return True

    def _sync_gdpr_after_login(self) -> None:
        key_str = f"k={self.aes_key}&i={self.aes_iv}"
        enc_key = rsa_pkcs1_v15_encrypt(key_str, self.rsa_n, self.rsa_e)
        _, err, body = self._tddp_post(
            HTTP_OP_GDPRCFG,
            0,
            data=f"set {enc_key}",
            include_id=True,
            use_gdpr=False,
            timeout=5.0,
        )
        if err != 0:
            raise WapError(f"TDDP GDPR session key sync failed ({err}): {body}")
        self.gdpr = True

    def init_password(self, new_password: str) -> None:
        self.session_id = ""
        self.gdpr = False
        has_gdpr = self._setup_gdpr_before_login()
        enc_new = tddp_security_encode(new_password)
        enc_empty = tddp_security_encode("")
        status, err, body = self._tddp_post(
            HTTP_CHGPWD,
            0,
            data=enc_new,
            extra_query=f"auth={urllib.parse.quote(enc_empty, safe='')}",
            include_id=False,
            use_gdpr=False,
            timeout=8.0,
        )
        if status >= 400 or (err is not None and err != 0):
            raise WapAuthError(f"TDDP initial password setup failed (HTTP {status}, code {err}): {body}")
        if has_gdpr:
            self.gdpr = False
        self.login(new_password)

    def login(self, password: str) -> None:
        self.session_id = ""
        self.gdpr = False
        has_gdpr = self._setup_gdpr_before_login()
        challenge = self._get_auth_challenge()
        if len(challenge) < 4:
            # Check if device is unauthenticated/open session
            _, aerr, abody = self._tddp_post(
                HTTP_AUTH, 1, data="", include_id=False, use_gdpr=False, timeout=4.0
            )
            challenge = [ln.strip() for ln in abody.splitlines() if ln.strip()]
            if aerr == 0 and len(challenge) < 4:
                raise WapAuthError("WAP is uninitialized (no admin password set yet)")
            if len(challenge) < 4:
                raise WapError(f"Unexpected TDDP auth challenge: {challenge!r}")

        nonce, dic = challenge[2], challenge[3]
        pwd_enc = tddp_security_encode(password)
        token = tddp_security_encode(nonce, pwd_enc, dic)
        status, err, body = self._tddp_post(
            HTTP_AUTH,
            0,
            data="",
            extra_query=f"id={urllib.parse.quote(token, safe='')}",
            include_id=False,
            use_gdpr=False,
            timeout=6.0,
        )
        if status >= 400 or err != 0:
            raise WapAuthError(f"TDDP login failed (wrong password or session locked): code={err} {body}")
        self.session_id = token
        if has_gdpr:
            self._sync_gdpr_after_login()

    def _read_blocks(self, block_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        req_str = "#".join(block_ids)
        status, err, body = self._tddp_post(HTTP_READ, 1, data=req_str, timeout=12.0)
        if status >= 400 or err != 0:
            raise WapError(f"TDDP read {req_str} failed (HTTP {status}, code {err})")
        return self.parse_blocks(body)

    def _write_blocks(
        self, blocks: List[Tuple[str, Dict[str, Any]]], asyn: int = 0, timeout: float = 15.0
    ) -> None:
        data = self.serialize_blocks(blocks)
        status, err, body = self._tddp_post(HTTP_WRITE, asyn, data=data, timeout=timeout)
        if status >= 400 or err != 0:
            raise WapError(f"TDDP write failed (HTTP {status}, code {err}): {body}")

    def get_info(self) -> Dict[str, Any]:
        blocks = self._read_blocks(
            [
                "0|1,0,0",
                "1|1,0,0",
                "4|1,0,0",
                "8|1,0,0",
                "32|1,0,0",
                "32|2,0,0",
                "33|1,1,0",
                "33|2,1,0",
            ]
        )
        portal_enable = "off"
        try:
            pb = self._read_blocks(["114|1,0,0"]).get("114|1,0,0", {})
            portal_enable = "on" if str(pb.get("enable", "0")) == "1" else "off"
        except WapError:
            pass

        dev = blocks.get("0|1,0,0", {})
        sysb = blocks.get("1|1,0,0", {})
        lan = blocks.get("4|1,0,0", {})
        dhcps = blocks.get("8|1,0,0", {})
        wb2 = blocks.get("32|1,0,0", {})
        wb5 = blocks.get("32|2,0,0", {})
        mb2 = blocks.get("33|1,1,0", {})
        mb5 = blocks.get("33|2,1,0", {})

        hw_ver = str(dev.get("hardVer", ""))
        fw_ver = str(dev.get("softVer", ""))
        meta = parse_version_metadata(hw_ver, fw_ver, str(dev.get("specialId", "")))

        mode_map = {"1": "router", "2": "ap", "3": "repeater", "4": "wisp", "5": "client", "6": "multissid"}
        ht_map = {"0": "auto", "1": "20", "2": "40", "3": "80"}
        tx_map = {"1": "high", "2": "middle", "3": "low"}

        w2_on = str(wb2.get("bEnabled", "0")) == "1" and str(mb2.get("bEnable", "0")) == "1"
        w5_on = str(wb5.get("bEnabled", "0")) == "1" and str(mb5.get("bEnable", "0")) == "1"
        sec5 = str(mb5.get("SecurityType", ""))

        return {
            "protocol": "tddp",
            "gdpr": self.gdpr,
            "hardware_version": hw_ver,
            "firmware_version": fw_ver,
            **meta,
            "mode": mode_map.get(str(sysb.get("mode", "")), str(sysb.get("mode", ""))),
            "lan_type": "static" if str(lan.get("smartIp", "")) == "1" else "dynamic",
            "lan_ip": str(lan.get("ip", "")),
            "lan_mask": str(lan.get("mask", "")),
            "lan_gw": str(lan.get("gateway", "")),
            "dhcp_enable": "on" if str(dhcps.get("enable", "0")) == "1" else "off",
            "wifi_2g_enable": "on" if w2_on else "off",
            "wifi_5g_enable": "on" if w5_on else "off",
            "ssid_5g": str(mb5.get("cSsid", "")),
            "hidden_5g": "on" if str(mb5.get("bBcastSsid", "1")) == "0" else "off",
            "encryption_5g": "psk" if sec5 == SEC_TYPE_WPA2_PSK_AES else sec5,
            "psk_version_5g": "rsn" if sec5 == SEC_TYPE_WPA2_PSK_AES else sec5,
            "psk_cipher_5g": "aes" if sec5 == SEC_TYPE_WPA2_PSK_AES else sec5,
            "psk_key_5g": str(mb5.get("cPskSecret", "")),
            "hwmode_5g": str(wb5.get("uBgnMode", "")),
            "htmode_5g": ht_map.get(str(wb5.get("uChannelWidth", "")), str(wb5.get("uChannelWidth", ""))),
            "channel_5g": str(wb5.get("uChannel", "")),
            "txpower_5g": tx_map.get(str(wb5.get("uPower", "")), str(wb5.get("uPower", ""))),
            "wmm_5g": "on" if str(wb5.get("bWMEEnabled", "1")) == "1" else "off",
            "shortgi_5g": "on" if str(wb5.get("bShortGI", "1")) == "1" else "off",
            "isolate_5g": "on" if str(wb5.get("bIsolationEnabled", "0")) == "1" else "off",
            "wps_enable": (
                "on"
                if str(mb5.get("bEnabled", "0")) == "1" or str(mb5.get("bEnRtPIN", "0")) == "1"
                else "off"
            ),
            "portal_enable": portal_enable,
        }

    def factory_reset(self) -> None:
        try:
            self._tddp_post(HTTP_RESET, 1, data="", timeout=10.0)
        except WapError:
            pass

    def flash_firmware(self, bin_path: str) -> None:
        # MERProxy upload checks auth via ?code=7&asyn=1 first, then posts multipart to ?code=3&asyn=0
        self._tddp_post(HTTP_AUTH, 1, data="", use_gdpr=False, timeout=5.0)
        with open(bin_path, "rb") as fp:
            file_bytes = fp.read()
        ctype, body = build_multipart_body(
            {}, "filename", os.path.basename(bin_path), file_bytes
        )
        status, _, raw = self.http.request(
            "POST",
            self._url(HTTP_UPLOAD, 0),
            body=body,
            headers={"Content-Type": ctype},
            timeout=60.0,
        )
        if status >= 400:
            raise WapError(f"TDDP firmware upload HTTP {status}")
        txt = raw.decode("utf-8", errors="replace").strip()
        m_ta = re.search(r"<(?:textarea|pre)[^>]*>([\s\S]*?)</(?:textarea|pre)>", txt, re.IGNORECASE)
        if m_ta:
            txt = m_ta.group(1).strip()
        if self.gdpr and txt:
            try:
                txt = aes128_cbc_decrypt_b64(txt, self.aes_key, self.aes_iv)
            except Exception:
                pass
        err, rest = self._split_code_and_body(txt)
        if err is not None and err != 0:
            raise WapError(f"TDDP firmware image rejected (code {err}): {rest}")

    def configure(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        sysb = self._read_blocks(["1|1,0,0"]).get("1|1,0,0", {})
        if str(sysb.get("mode", "")) != SYSTEM_MODE_AP:
            try:
                self._tddp_post(
                    HTTP_CHGMODE,
                    0,
                    data="1",
                    extra_query=f"mode={SYSTEM_MODE_AP}",
                    timeout=15.0,
                )
            except WapError:
                pass
            return {"mode_switched": True}

        # Mark Quick Setup wizard bit complete for AP mode (bit 2 -> 4 or mode sign 2)
        try:
            cur_wzd = int(str(sysb.get("setWzd", "0")) or "0")
            if (cur_wzd & 4) == 0:
                self._write_blocks([("1|1,0,0", {"setWzd": cur_wzd | 4})])
        except (ValueError, WapError):
            pass

        # 1. Disable Smart Connect if present
        try:
            sc = self._read_blocks(["54|1,0,0"]).get("54|1,0,0", {})
            if str(sc.get("enable", "0")) == "1":
                self._write_blocks([("54|1,0,0", {"enable": 0})])
        except WapError:
            pass

        # 2. Disable Guest 2.4G & 5G and Captive Portal
        for guest_layer in ("33|1,2,0", "33|2,2,0"):
            try:
                gb = self._read_blocks([guest_layer]).get(guest_layer, {})
                if str(gb.get("bEnable", "0")) == "1":
                    self._write_blocks([(guest_layer, {"bEnable": 0})])
            except WapError:
                pass
        try:
            pb = self._read_blocks(["114|1,0,0"]).get("114|1,0,0", {})
            if str(pb.get("enable", "0")) == "1":
                self._write_blocks([("114|1,0,0", {"enable": 0})])
        except WapError:
            pass

        # 3. Disable 2.4 GHz radio + WPS on 2.4 GHz
        self._write_blocks(
            [
                ("33|1,1,0", {"bEnable": 0, "bEnabled": 0, "bEnRtPIN": 0}),
                ("32|1,0,0", {"bEnabled": 0}),
            ]
        )

        # 4. Configure 5 GHz radio + WMM/ShortGI/AP Isolation + WPS disabled
        wb5 = self._read_blocks(["32|2,0,0"]).get("32|2,0,0", {})
        ht_code_map = {"auto": "0", "20": "1", "40": "2", "80": "3"}
        tx_code_map = {"high": "1", "middle": "2", "medium": "2", "low": "3"}
        ht_code = ht_code_map.get(str(cfg["htmode"]).lower(), "2")
        tx_code = tx_code_map.get(str(cfg["txpower"]).lower(), "1")

        wb5_update: Dict[str, Any] = {
            "bEnabled": 1,
            "uChannel": str(cfg["channel"]),
            "uBgnMode": WLAN_MODE_11AC_MIXED_5G,
            "uChannelWidth": ht_code,
            "uPower": tx_code,
            "bWMEEnabled": 1,
            "bShortGI": 1,
            "bIsolationEnabled": 1 if cfg["isolate"] else 0,
        }
        if wb5.get("uRegionIndex"):
            wb5_update["uRegionIndex"] = wb5["uRegionIndex"]
        if wb5.get("currentCountryName"):
            wb5_update["currentCountryName"] = wb5["currentCountryName"]

        mb5_update: Dict[str, Any] = {
            "bEnable": 1,
            "bBcastSsid": 1,
            "cSsid": cfg["ssid"],
            "SecurityType": SEC_TYPE_WPA2_PSK_AES,
            "bSecurityEnable": 1,
            "uAuthType": 3,
            "uPSKSecOpt": 2,
            "uPSKEncryptType": 3,
            "cPskSecret": cfg["wifi_password"],
            "bEnabled": 0,
            "bEnRtPIN": 0,
        }
        self._write_blocks([("32|2,0,0", wb5_update), ("33|2,1,0", mb5_update)], timeout=20.0)

        # 5. Disable internal DHCP server
        try:
            dhcps = self._read_blocks(["8|1,0,0"]).get("8|1,0,0", {})
            if str(dhcps.get("enable", "0")) != "0":
                self._write_blocks([("8|1,0,0", {"enable": 0})])
        except WapError:
            pass

        if cfg.get("skip_lan"):
            return {"mode_switched": False, "ip_changed": False}

        # 6. Apply Static LAN IPv4 last
        lan = self._read_blocks(["4|1,0,0"]).get("4|1,0,0", {})
        cur_ip = str(lan.get("ip", ""))
        cur_mask = str(lan.get("mask", ""))
        cur_smart = str(lan.get("smartIp", ""))
        cur_gw = str(lan.get("gateway", ""))
        want_ip = str(cfg["lan_ip"])
        want_mask = str(cfg["lan_mask"])
        want_gw = str(cfg["lan_gw"])

        if cur_smart == "1" and cur_ip == want_ip and cur_mask == want_mask and cur_gw == want_gw:
            return {"mode_switched": False, "ip_changed": False}

        try:
            self._write_blocks(
                [
                    (
                        "4|1,0,0",
                        {
                            "ip": want_ip,
                            "mask": want_mask,
                            "smartIp": 1,
                            "gateway": want_gw,
                        },
                    )
                ],
                timeout=8.0,
            )
        except WapError:
            pass
        return {"mode_switched": False, "ip_changed": cur_ip != want_ip}


def connect_backend(host: str, port: int = 80, interface: Optional[str] = None) -> Tuple[Any, Dict[str, Any]]:
    """Auto-detect whether the target WA1201 runs LuCI (v1/v2) or TDDP/MERProxy (v3+)."""
    transport = HttpTransport(host=host, port=port, interface=interface)

    luci = LuciWapBackend(transport)
    p_luci = luci.probe()
    if p_luci:
        return luci, p_luci

    tddp = TddpWapBackend(transport)
    p_tddp = tddp.probe()
    if p_tddp:
        return tddp, p_tddp

    raise WapError(f"No supported TL-WA1201 HTTP management API detected on {host}:{port}")


def extract_firmware_file(input_path: str, out_dir: str) -> str:
    """Return path to a .bin firmware image, extracting from .zip if needed."""
    if not os.path.isfile(input_path):
        raise WapError(f"Firmware file not found: {input_path}")
    if input_path.lower().endswith(".bin"):
        return input_path
    if input_path.lower().endswith(".zip"):
        os.makedirs(out_dir, exist_ok=True)
        with zipfile.ZipFile(input_path, "r") as zf:
            bins = [n for n in zf.namelist() if n.lower().endswith(".bin") and not n.endswith("/")]
            if not bins:
                raise WapError(f"No .bin firmware image found inside {input_path}")
            chosen = bins[0]
            dest = os.path.join(out_dir, os.path.basename(chosen))
            with zf.open(chosen) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            return dest
    raise WapError(f"Unsupported firmware archive format (expected .bin or .zip): {input_path}")


def discover_and_cache_firmware(
    hw_major: str,
    region: str,
    protocol: str,
    current_build: str,
    cache_dir: str,
) -> Dict[str, Any]:
    """Check official TP-Link support page for newer matching firmware and cache locally."""
    if hw_major not in ("2", "3") or region not in ("EU", "US"):
        return {
            "status": "unsupported",
            "reason": f"Automatic lookup requires hardware v2/v3 with EU/US region (got v{hw_major or '?'} / {region or 'unknown'})",
        }

    os.makedirs(cache_dir, exist_ok=True)
    meta_path = os.path.join(cache_dir, f"latest_v{hw_major}_{region}_{protocol}.json")
    site_locale = "en" if region == "EU" else "us"
    support_url = f"https://www.tp-link.com/{site_locale}/support/download/tl-wa1201/v{hw_major}/"

    candidates: List[Tuple[str, str]] = []
    try:
        req = urllib.request.Request(
            support_url,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HallspeakKit/1.0"},
        )
        html = urllib.request.urlopen(req, timeout=12).read().decode("utf-8", errors="ignore")
        raw_urls = set(
            re.findall(r'https://static\.tp-link\.com/upload/firmware/[^"\'<>]+\.zip', html, re.I)
        )
        for raw_u in raw_urls:
            base = os.path.basename(raw_u)
            # Skip irreversible V3 TPOS migration images so V3 stays on verified MERProxy
            if "tpos" in base.lower() or (hw_major == "3" and re.search(r"250815|2026-", base)):
                continue
            bdate = ""
            m8 = re.search(r"(20\d{6})", base)
            if m8:
                bdate = m8.group(1)
            else:
                m_dash = re.search(r"(20\d{2})-(\d{2})-(\d{2})", base)
                if m_dash:
                    bdate = "".join(m_dash.groups())
                else:
                    m6 = re.search(r"_(\d{6})\.zip$", base, re.I)
                    if m6:
                        bdate = "20" + m6.group(1)
            if bdate:
                # Properly percent-encode spaces in TP-Link URLs
                parts = urllib.parse.urlsplit(raw_u)
                clean_u = urllib.parse.urlunsplit(
                    (parts.scheme, parts.netloc, urllib.parse.quote(urllib.parse.unquote(parts.path)), "", "")
                )
                candidates.append((bdate, clean_u))
    except Exception:
        candidates = []

    best_build = ""
    best_url = ""
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        best_build, best_url = candidates[0]
        with open(meta_path, "w", encoding="utf-8") as fp:
            json.dump({"build_date": best_build, "url": best_url}, fp)
    elif os.path.isfile(meta_path):
        try:
            cached_meta = json.load(open(meta_path, "r", encoding="utf-8"))
            best_build = str(cached_meta.get("build_date", ""))
            best_url = str(cached_meta.get("url", ""))
        except Exception:
            pass

    if not best_build or not best_url:
        return {"status": "offline", "reason": "Laptop is offline and no cached WA1201 firmware metadata found"}

    if current_build and len(current_build) == 8 and current_build >= best_build:
        return {"status": "up_to_date", "build_date": best_build}

    zip_name = urllib.parse.unquote(os.path.basename(urllib.parse.urlsplit(best_url).path))
    safe_zip_name = re.sub(r"[^A-Za-z0-9._()-]+", "_", zip_name)
    local_zip = os.path.join(cache_dir, safe_zip_name)

    if not os.path.isfile(local_zip) or os.path.getsize(local_zip) < 500_000:
        tmp_zip = local_zip + ".part"
        try:
            req = urllib.request.Request(
                best_url,
                headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) HallspeakKit/1.0"},
            )
            with urllib.request.urlopen(req, timeout=45) as resp, open(tmp_zip, "wb") as out:
                shutil.copyfileobj(resp, out)
            os.replace(tmp_zip, local_zip)
        except Exception as exc:
            try:
                os.remove(tmp_zip)
            except OSError:
                pass
            return {"status": "offline", "reason": f"Firmware download failed: {exc}"}

    bin_path = extract_firmware_file(local_zip, cache_dir)
    sha256 = hashlib.sha256(open(bin_path, "rb").read()).hexdigest()
    return {
        "status": "ready",
        "build_date": best_build,
        "bin_path": bin_path,
        "sha256": sha256,
        "source_url": best_url,
    }


def validate_firmware_matches_hardware(bin_path: str, hw_major: str) -> None:
    """Prevent accidentally uploading a v2 image to a v3 unit or vice versa."""
    bname = os.path.basename(bin_path).lower()
    size = os.path.getsize(bin_path)
    if size < 500_000 or size > 34_000_000:
        raise WapError(f"Firmware image size ({size} bytes) is outside valid range")
    m = re.search(r"wa1201[_-]?v(\d+)", bname)
    if m and hw_major and m.group(1) != hw_major:
        raise WapError(
            f"Firmware image '{os.path.basename(bin_path)}' targets hardware v{m.group(1)}, "
            f"but connected WAP is hardware v{hw_major}"
        )


def require_env_password(var_name: str) -> str:
    val = os.environ.get(var_name, "")
    if not val:
        raise WapError(f"Environment variable {var_name} is required")
    return val


def parse_host_port(raw_host: str, default_port: int) -> Tuple[str, int]:
    if ":" in raw_host and not raw_host.startswith("["):
        h, p = raw_host.rsplit(":", 1)
        return h, int(p)
    return raw_host, default_port


def main() -> int:
    parser = argparse.ArgumentParser(description="TP-Link TL-WA1201 headless HTTP provisioning tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--host", required=True, help="WAP IPv4 address (or host:port)")
        p.add_argument("--port", type=int, default=80, help="HTTP port (default: 80)")
        p.add_argument("--interface", default="", help="Bind HTTP sockets to Ethernet interface")

    p_probe = sub.add_parser("probe", help="Unauthenticated HTTP & factory-default probe")
    add_common(p_probe)

    p_init = sub.add_parser("init", help="Set initial admin password on factory-fresh WAP")
    add_common(p_init)

    p_info = sub.add_parser("info", help="Authenticate and print WAP info as JSON")
    add_common(p_info)

    p_reset = sub.add_parser("reset", help="Authenticate and trigger programmatic factory reset")
    add_common(p_reset)

    p_extract = sub.add_parser("extract-fw", help="Extract .bin image from .zip or validate .bin")
    p_extract.add_argument("--input", required=True)
    p_extract.add_argument("--out-dir", required=True)

    p_fetch = sub.add_parser("fetch-firmware", help="Check/download official firmware into cache")
    p_fetch.add_argument("--hw-major", required=True)
    p_fetch.add_argument("--region", required=True)
    p_fetch.add_argument("--protocol", required=True)
    p_fetch.add_argument("--current-build", default="")
    p_fetch.add_argument("--cache-dir", required=True)

    p_flash = sub.add_parser("flash", help="Upload and flash firmware .bin image")
    add_common(p_flash)
    p_flash.add_argument("--file", required=True, help="Path to .bin firmware image")
    p_flash.add_argument("--hw-major", default="", help="Connected WAP hardware major version")

    p_cfg = sub.add_parser("configure", help="Apply Hallspeak AP configuration")
    add_common(p_cfg)
    p_cfg.add_argument("--ssid", default="Hallspeak-Audio")
    p_cfg.add_argument("--channel", type=int, default=36)
    p_cfg.add_argument("--htmode", default="40")
    p_cfg.add_argument("--txpower", default="high")
    p_cfg.add_argument("--isolate", type=int, choices=(0, 1), default=1)
    p_cfg.add_argument("--lan-ip", default="10.10.10.2")
    p_cfg.add_argument("--lan-mask", default="255.255.255.0")
    p_cfg.add_argument("--lan-gw", default="10.10.10.1")
    p_cfg.add_argument("--skip-lan", action="store_true")

    p_ver = sub.add_parser("verify", help="Verify applied WAP configuration on final IP")
    add_common(p_ver)
    p_ver.add_argument("--expected-ssid", default="Hallspeak-Audio")
    p_ver.add_argument("--expected-channel", type=int, default=36)
    p_ver.add_argument("--expected-htmode", default="40")
    p_ver.add_argument("--expected-isolate", type=int, choices=(0, 1), default=1)
    p_ver.add_argument("--expected-ip", default="10.10.10.2")

    args = parser.parse_args()

    try:
        if args.cmd == "extract-fw":
            out_bin = extract_firmware_file(args.input, args.out_dir)
            print(json.dumps({"bin_path": out_bin}))
            return 0

        if args.cmd == "fetch-firmware":
            res = discover_and_cache_firmware(
                hw_major=args.hw_major,
                region=args.region,
                protocol=args.protocol,
                current_build=args.current_build,
                cache_dir=args.cache_dir,
            )
            print(json.dumps(res))
            return 0

        host, port = parse_host_port(args.host, args.port)
        iface = args.interface or None

        if args.cmd == "probe":
            _, probe_info = connect_backend(host, port=port, interface=iface)
            print(json.dumps(probe_info))
            return 0

        backend, probe_info = connect_backend(host, port=port, interface=iface)
        admin_pass = require_env_password("WAP_ADMIN_PASS")

        if args.cmd == "init":
            if probe_info.get("state") != "uninitialized":
                backend.login(admin_pass)
                print(json.dumps({"status": "already_initialized", "protocol": backend.protocol_name}))
                return 0
            backend.init_password(admin_pass)
            print(json.dumps({"status": "initialized", "protocol": backend.protocol_name}))
            return 0

        backend.login(admin_pass)

        if args.cmd == "info":
            print(json.dumps(backend.get_info()))
            return 0

        if args.cmd == "reset":
            backend.factory_reset()
            print(json.dumps({"status": "reset_triggered", "protocol": backend.protocol_name}))
            return 0

        if args.cmd == "flash":
            validate_firmware_matches_hardware(args.file, args.hw_major)
            backend.flash_firmware(args.file)
            print(json.dumps({"status": "flashing", "protocol": backend.protocol_name}))
            return 0

        if args.cmd == "configure":
            if args.channel not in ALLOWED_NON_DFS_5G_CHANNELS:
                raise WapError(
                    f"Channel {args.channel} is not an allowed non-DFS 5 GHz channel "
                    f"(allowed: {sorted(ALLOWED_NON_DFS_5G_CHANNELS)})"
                )
            wifi_pass = require_env_password("WAP_WIFI_PASS")
            if len(wifi_pass) < 8 or len(wifi_pass) > 63:
                raise WapError("Wi-Fi WPA2 passphrase must be 8 to 63 ASCII characters")
            res = backend.configure(
                {
                    "ssid": args.ssid,
                    "wifi_password": wifi_pass,
                    "channel": args.channel,
                    "htmode": args.htmode,
                    "txpower": args.txpower,
                    "isolate": bool(args.isolate),
                    "lan_ip": args.lan_ip,
                    "lan_mask": args.lan_mask,
                    "lan_gw": args.lan_gw,
                    "skip_lan": args.skip_lan,
                }
            )
            print(json.dumps({"status": "ok", "protocol": backend.protocol_name, **res}))
            return 0

        if args.cmd == "verify":
            info = backend.get_info()
            problems: List[str] = []
            if info.get("mode") != "ap":
                problems.append(f"mode={info.get('mode')!r} (expected 'ap')")
            if info.get("wifi_2g_enable") != "off":
                problems.append(f"wifi_2g_enable={info.get('wifi_2g_enable')!r} (expected 'off')")
            if info.get("wifi_5g_enable") != "on":
                problems.append(f"wifi_5g_enable={info.get('wifi_5g_enable')!r} (expected 'on')")
            if info.get("ssid_5g") != args.expected_ssid:
                problems.append(f"ssid_5g={info.get('ssid_5g')!r} (expected {args.expected_ssid!r})")
            if str(info.get("channel_5g")) != str(args.expected_channel):
                problems.append(
                    f"channel_5g={info.get('channel_5g')!r} (expected '{args.expected_channel}')"
                )
            if str(info.get("htmode_5g")) != str(args.expected_htmode):
                problems.append(
                    f"htmode_5g={info.get('htmode_5g')!r} (expected '{args.expected_htmode}')"
                )
            if info.get("wps_enable") != "off":
                problems.append(f"wps_enable={info.get('wps_enable')!r} (expected 'off')")
            if info.get("portal_enable") != "off":
                problems.append(f"portal_enable={info.get('portal_enable')!r} (expected 'off')")
            if info.get("dhcp_enable") != "off":
                problems.append(f"dhcp_enable={info.get('dhcp_enable')!r} (expected 'off')")
            want_iso = "on" if args.expected_isolate else "off"
            if info.get("isolate_5g") != want_iso:
                problems.append(f"isolate_5g={info.get('isolate_5g')!r} (expected {want_iso!r})")
            if info.get("lan_ip") != args.expected_ip:
                problems.append(f"lan_ip={info.get('lan_ip')!r} (expected {args.expected_ip!r})")

            if problems:
                raise WapError("Post-configuration verification mismatches: " + "; ".join(problems))
            print(json.dumps({"status": "verified", "info": info}))
            return 0

    except WapAuthError as exc:
        print(f"AUTH_ERROR: {exc}", file=sys.stderr)
        return 2
    except WapError as exc:
        print(f"WAP_ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
