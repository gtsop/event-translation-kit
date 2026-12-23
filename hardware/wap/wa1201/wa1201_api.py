"""HTTP provisioning client for TP-Link TL-WA1201 access points.

Supports both firmware stacks shipped across TL-WA1201 hardware revisions:
- LuCI HTTP API (/cgi-bin/luci/;stok=<token>/...) on TL-WA1201 v1/v2
- TDDP / MERProxy HTTP API (/?code=<op>&asyn=<0|1>&id=<token>) on TL-WA1201 v3+
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from hardware.base import BoundHTTPConnection

TDDP_DEFAULT_KEY = "RDpbLfCPsJZ7fiv"
TDDP_DEFAULT_DICT = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4r"
    "BL3cD02KZciXTysVXiV8ngg6vL48rPJyAUw0HurW20xqxv9aYb4M9wK1Ae0wlro5"
    "10qXeU07kV57fQMc8L6aLgMLwygtc0F10a0Dg70TOoouyFhdysuRMO51yY5ZlOZZ"
    "LEal1h0t9YQW0Ko7oBwmCAHoic4HYbUyVeU3sfQ1xtXcPcf1aT303wAQhv66qzW"
)

HTTP_WRITE = 1
HTTP_READ = 2
HTTP_UPLOAD = 3
HTTP_RESET = 5
HTTP_AUTH = 7
HTTP_CHGPWD = 10
HTTP_CHGMODE = 13
HTTP_OP_GDPRCFG = 16

SYSTEM_MODE_AP = "2"
WLAN_MODE_11AC_MIXED_5G = "104"
SEC_TYPE_WPA2_PSK_AES = "2"

ALLOWED_NON_DFS_5G_CHANNELS = {36, 40, 44, 48, 149, 153, 157, 161, 165}
MAX_FIRMWARE_BYTES = 34_000_000


class WapError(RuntimeError):
    """Raised when an HTTP/API operation against the WAP fails."""


class WapAuthError(WapError):
    """Raised when authentication with the WAP fails."""


def rsa_pkcs1_v15_encrypt(plaintext: str, n_hex: str, e_hex: str) -> str:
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
        pad.extend(x for x in os.urandom(pad_len - len(pad)) if x != 0)
    block = bytes([0x00, 0x02]) + bytes(pad[:pad_len]) + b"\x00" + msg
    c_int = pow(int.from_bytes(block, "big"), e_int, n_int)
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


def _aes128_cbc_raw(data: bytes, key_ascii: str, iv_ascii: str, *, encrypt: bool) -> bytes:
    key_b = key_ascii.encode("utf-8")
    iv_b = iv_ascii.encode("utf-8")
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        cipher = Cipher(algorithms.AES(key_b), modes.CBC(iv_b))
        ctx = cipher.encryptor() if encrypt else cipher.decryptor()
        return ctx.update(data) + ctx.finalize()
    except ImportError:
        mode_flag = "-e" if encrypt else "-d"
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", mode_flag, "-nopad", "-K", key_b.hex(), "-iv", iv_b.hex()],
            input=data,
            capture_output=True,
            check=True,
        )
        return proc.stdout


def aes128_cbc_encrypt_b64(plaintext: str, key_ascii: str, iv_ascii: str) -> str:
    ct = _aes128_cbc_raw(pkcs7_pad(plaintext.encode("utf-8"), 16), key_ascii, iv_ascii, encrypt=True)
    return base64.b64encode(ct).decode("ascii")


def aes128_cbc_decrypt_b64(cipher_b64: str, key_ascii: str, iv_ascii: str) -> str:
    pt = _aes128_cbc_raw(base64.b64decode(cipher_b64.strip()), key_ascii, iv_ascii, encrypt=False)
    return pkcs7_unpad(pt, 16).decode("utf-8")


def tddp_security_encode(
    password: str,
    short_key: str = TDDP_DEFAULT_KEY,
    dictionary: str = TDDP_DEFAULT_DICT,
) -> str:
    len_p = len(password)
    len_k = len(short_key)
    len_d = len(dictionary)
    out: List[str] = []
    for idx in range(max(len_p, len_k)):
        cp = 187 if idx >= len_p else ord(password[idx])
        ck = 187 if idx >= len_k else ord(short_key[idx])
        out.append(dictionary[(cp ^ ck) % len_d])
    return "".join(out)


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
    m_hw = re.search(r"\bv(\d+)", hw_ver, re.IGNORECASE)
    hw_major = m_hw.group(1) if m_hw else ""

    spec = special_id_raw.strip().upper()[:4]
    if not spec:
        m_sp = re.search(r"\(([0-9A-Fa-f]{4})\)", fw_ver)
        if m_sp:
            spec = m_sp.group(1).upper()

    region = "EU" if spec == "4555" else ("US" if spec == "5553" else "")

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
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'.encode("utf-8")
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
        self.stok = ""
        self.aes_mode = False
        self.aes_key = ""
        self.aes_iv = ""
        self.sign_n = ""
        self.sign_e = ""
        self.seq = 0
        self.pwd_n = ""
        self.pwd_e = ""
        self.md5_hash = ""
        self.logged_in = False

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
        sig_plain = (
            f"k={self.aes_key}&i={self.aes_iv}&h={self.md5_hash}&s={self.seq + encrypted_len}"
            if include_aes_key
            else f"h={self.md5_hash}&s={self.seq + encrypted_len}"
        )
        mod_bytes = (int(self.sign_n, 16).bit_length() + 7) // 8
        chunk_len = max(16, mod_bytes - 11)
        return "".join(
            rsa_pkcs1_v15_encrypt(sig_plain[idx : idx + chunk_len], self.sign_n, self.sign_e)
            for idx in range(0, len(sig_plain), chunk_len)
        )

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
            return json.loads(aes128_cbc_decrypt_b64(outer["data"], self.aes_key, self.aes_iv))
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
        return {
            "reachable": True,
            "protocol": "luci",
            "state": "uninitialized" if bool(data.get("is_default")) else "initialized",
        }

    def _negotiate_keys(self, password: str) -> None:
        self.stok = ""
        self.http.cookies.clear()
        self.logged_in = False
        self.aes_mode = False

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
        last_err: Optional[Exception] = None
        for attempt in range(3):
            if attempt > 0:
                time.sleep(1.0)
            try:
                self.login(new_password)
                return
            except WapError as exc:
                last_err = exc
        if last_err is not None:
            raise last_err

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
            "dhcp_enable": str(dhcps.get("enable") or "off"),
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
            "wps_enable": str(wps.get("wps") or "off"),
            "portal_enable": str(portal.get("enable_portal") or "off"),
        }

    def factory_reset(self) -> None:
        try:
            res = self._api_call("admin/firmware?form=config", [("operation", "factory")], timeout=10.0)
            if isinstance(res, dict) and res.get("success") is False:
                raise WapError(f"LuCI factory reset rejected: {res}")
        except WapError as exc:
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
        m_ta = re.search(r"<textarea[^>]*>([\s\S]*?)</textarea>", txt, re.IGNORECASE)
        if m_ta:
            txt = m_ta.group(1).strip()
        if txt:
            res = json.loads(txt)
            if isinstance(res.get("data"), str) and "success" not in res and self.aes_mode:
                res = json.loads(aes128_cbc_decrypt_b64(res["data"], self.aes_key, self.aes_iv))
            if not res.get("success"):
                raise WapError(f"WAP rejected firmware image (nvrammanager check failed): {res}")

        try:
            chk = self._api_call("admin/firmware?form=upgrade", [("operation", "checklast")], timeout=15.0)
            if isinstance(chk, dict) and chk.get("success") is False:
                err = str(chk.get("errorcode", ""))
                if err and err != "permission denied":
                    raise WapError(f"LuCI checklast reported error: {chk}")
        except WapError:
            pass

    def configure(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        sysmode = self._read_form("admin/system?form=sysmode")
        if str(sysmode.get("mode", "")).lower() != "ap":
            for form_path, tmo in (("admin/system?form=change_ip", 8.0), ("admin/system?form=sysmode", 20.0)):
                try:
                    self._write_form(form_path, {"mode": "ap"}, timeout=tmo)
                except WapError:
                    pass
            return {"mode_switched": True}

        reg = self._read_form("admin/wireless?form=region")
        cap = reg.get("capability") if isinstance(reg.get("capability"), dict) else {}
        if str(reg.get("support_smart_connect", "")).lower() == "yes":
            try:
                sc = self._read_form("admin/wireless?form=smart_connect")
                if str(sc.get("smart_enable", "")).lower() == "on":
                    self._write_form("admin/wireless?form=smart_connect", {"smart_enable": "off"})
            except WapError:
                pass

        chan_str = str(cfg["channel"])
        avail_5g = [str(c) for c in (cap.get("channel_5g") or [])]
        if avail_5g and chan_str not in avail_5g:
            non_dfs_avail = [c for c in avail_5g if c.isdigit() and int(c) in ALLOWED_NON_DFS_5G_CHANNELS]
            raise WapError(
                f"5 GHz channel {chan_str} not available in WAP region "
                f"(non-DFS available: {non_dfs_avail or avail_5g})"
            )

        for gform in ("guest_2g", "guest_5g"):
            try:
                gd = self._read_form(f"admin/wireless?form={gform}")
                if str(gd.get("enable", "")).lower() == "on":
                    payload = {k: v for k, v in gd.items() if not isinstance(v, (dict, list))}
                    payload["enable"] = "off"
                    self._write_form(f"admin/wireless?form={gform}", payload)
            except WapError:
                pass

        try:
            portal = self._read_form("admin/portal?form=portal")
            if str(portal.get("enable_portal", "")).lower() == "on":
                p_out = {k: v for k, v in portal.items() if not isinstance(v, (dict, list))}
                p_out["enable_portal"] = "off"
                self._write_form("admin/portal?form=portal", p_out)
        except WapError:
            pass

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

        lan = self._read_form("admin/network?form=lan_ipv4")
        cur_ip = str(lan.get("ipaddr", ""))
        cur_prefix = ".".join(cur_ip.split(".")[:3]) if cur_ip.count(".") == 3 else "192.168.0"

        try:
            dhcps = self._read_form("admin/dhcps?form=setting")
            if str(dhcps.get("enable", "")).lower() not in ("off", ""):
                pool_candidates: List[Tuple[str, str]] = [
                    (f"{cur_prefix}.100", f"{cur_prefix}.199"),
                ]
                rep_start = str(dhcps.get("ipaddr_start", ""))
                rep_end = str(dhcps.get("ipaddr_end", ""))
                if rep_start and rep_end and (rep_start, rep_end) not in pool_candidates:
                    pool_candidates.insert(0, (rep_start, rep_end))
                for p_start, p_end in pool_candidates:
                    try:
                        self._write_form(
                            "admin/dhcps?form=setting",
                            {
                                "enable": "off",
                                "ipaddr_start": p_start,
                                "ipaddr_end": p_end,
                                "leasetime": str(dhcps.get("leasetime") or "120"),
                                "gateway": str(dhcps.get("gateway") or ""),
                                "domain": str(dhcps.get("domain") or ""),
                                "pri_dns": str(dhcps.get("pri_dns") or ""),
                                "snd_dns": str(dhcps.get("snd_dns") or ""),
                            },
                            timeout=12.0,
                        )
                        break
                    except WapError:
                        continue
        except WapError:
            pass

        if cfg.get("skip_lan"):
            return {"mode_switched": False, "ip_changed": False}

        want_ip = str(cfg["lan_ip"])
        want_mask = str(cfg["lan_mask"])
        want_gw = str(cfg["lan_gw"])

        if (
            str(lan.get("lan_type", "")) == "static"
            and cur_ip == want_ip
            and str(lan.get("mask_type", "")) == want_mask
            and str(lan.get("lan_gw", "")) == want_gw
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
            pass
        return {"mode_switched": False, "ip_changed": cur_ip != want_ip}


class TddpWapBackend:
    """TP-Link MERProxy / TDDP HTTP backend (/?code=<op>&asyn=<0|1>&id=<token>)."""

    protocol_name = "tddp"

    def __init__(self, http_client: HttpTransport) -> None:
        self.http = http_client
        self.session_id = ""
        self.gdpr = False
        self.rsa_n = ""
        self.rsa_e = ""
        self.seq = 0
        self.aes_key = ""
        self.aes_iv = ""

    @staticmethod
    def _split_code_and_body(text: str) -> Tuple[Optional[int], str]:
        m = re.search(r"\r\n|\r|\n", text)
        if not m:
            return (int(text), "") if (text and text.isdigit()) else (None, text)
        first, rest = text[: m.start()], text[m.end() :]
        return (int(first), rest) if (first and first.isdigit()) else (None, text)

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
            sig_parts = [
                rsa_pkcs1_v15_encrypt(sig_raw[idx : idx + 53], self.rsa_n, self.rsa_e)
                for idx in range(0, len(sig_raw), 53)
            ]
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
        _, _, body = self._tddp_post(HTTP_READ, 1, data="", include_id=False, use_gdpr=False, timeout=4.0)
        return [ln.strip() for ln in body.splitlines() if ln.strip()]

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

        is_uninit = (err_code == 0 and status == 200) or (len(lines) >= 1 and lines[0] == "5")
        if not is_uninit and len(lines) < 3:
            return None

        info: Dict[str, Any] = {
            "reachable": True,
            "protocol": "tddp",
            "state": "uninitialized" if is_uninit else "initialized",
        }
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
        enc_key = rsa_pkcs1_v15_encrypt(f"k={self.aes_key}&i={self.aes_iv}", self.rsa_n, self.rsa_e)
        _, err, body = self._tddp_post(
            HTTP_OP_GDPRCFG, 0, data=f"set {enc_key}", include_id=True, use_gdpr=False, timeout=5.0
        )
        if err != 0:
            raise WapError(f"TDDP GDPR session key sync failed ({err}): {body}")
        self.gdpr = True

    def init_password(self, new_password: str) -> None:
        self.session_id = ""
        self.gdpr = False
        self._setup_gdpr_before_login()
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
        self.gdpr = False
        self.login(new_password)

    def login(self, password: str) -> None:
        self.session_id = ""
        self.gdpr = False
        has_gdpr = self._setup_gdpr_before_login()
        challenge = self._get_auth_challenge()
        if len(challenge) < 4:
            _, aerr, abody = self._tddp_post(
                HTTP_AUTH, 1, data="", include_id=False, use_gdpr=False, timeout=4.0
            )
            challenge = [ln.strip() for ln in abody.splitlines() if ln.strip()]
            if aerr == 0 and len(challenge) < 4:
                raise WapAuthError("WAP is uninitialized (no admin password set yet)")
            if len(challenge) < 4:
                raise WapError(f"Unexpected TDDP auth challenge: {challenge!r}")

        nonce, dic = challenge[2], challenge[3]
        token = tddp_security_encode(nonce, tddp_security_encode(password), dic)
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
        status, err, body = self._tddp_post(
            HTTP_WRITE, asyn, data=self.serialize_blocks(blocks), timeout=timeout
        )
        if status >= 400 or err != 0:
            raise WapError(f"TDDP write failed (HTTP {status}, code {err}): {body}")

    def get_info(self) -> Dict[str, Any]:
        blocks = self._read_blocks(
            ["0|1,0,0", "1|1,0,0", "4|1,0,0", "8|1,0,0", "32|1,0,0", "32|2,0,0", "33|1,1,0", "33|2,1,0"]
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
        self._tddp_post(HTTP_AUTH, 1, data="", use_gdpr=False, timeout=5.0)
        with open(bin_path, "rb") as fp:
            file_bytes = fp.read()
        ctype, body = build_multipart_body({}, "filename", os.path.basename(bin_path), file_bytes)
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
                    HTTP_CHGMODE, 0, data="1", extra_query=f"mode={SYSTEM_MODE_AP}", timeout=15.0
                )
            except WapError:
                pass
            return {"mode_switched": True}

        try:
            cur_wzd = int(str(sysb.get("setWzd", "0")) or "0")
            if (cur_wzd & 4) == 0:
                self._write_blocks([("1|1,0,0", {"setWzd": cur_wzd | 4})])
        except (ValueError, WapError):
            pass

        try:
            sc = self._read_blocks(["54|1,0,0"]).get("54|1,0,0", {})
            if str(sc.get("enable", "0")) == "1":
                self._write_blocks([("54|1,0,0", {"enable": 0})])
        except WapError:
            pass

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

        self._write_blocks(
            [
                ("33|1,1,0", {"bEnable": 0, "bEnabled": 0, "bEnRtPIN": 0}),
                ("32|1,0,0", {"bEnabled": 0}),
            ]
        )

        wb5 = self._read_blocks(["32|2,0,0"]).get("32|2,0,0", {})
        ht_code_map = {"auto": "0", "20": "1", "40": "2", "80": "3"}
        tx_code_map = {"high": "1", "middle": "2", "medium": "2", "low": "3"}

        wb5_update: Dict[str, Any] = {
            "bEnabled": 1,
            "uChannel": str(cfg["channel"]),
            "uBgnMode": WLAN_MODE_11AC_MIXED_5G,
            "uChannelWidth": ht_code_map.get(str(cfg["htmode"]).lower(), "2"),
            "uPower": tx_code_map.get(str(cfg["txpower"]).lower(), "1"),
            "bWMEEnabled": 1,
            "bShortGI": 1,
            "bIsolationEnabled": 1 if cfg["isolate"] else 0,
        }
        for key in ("uRegionIndex", "currentCountryName"):
            if wb5.get(key):
                wb5_update[key] = wb5[key]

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

        try:
            dhcps = self._read_blocks(["8|1,0,0"]).get("8|1,0,0", {})
            if str(dhcps.get("enable", "0")) != "0":
                self._write_blocks([("8|1,0,0", {"enable": 0})])
        except WapError:
            pass

        if cfg.get("skip_lan"):
            return {"mode_switched": False, "ip_changed": False}

        lan = self._read_blocks(["4|1,0,0"]).get("4|1,0,0", {})
        cur_ip = str(lan.get("ip", ""))
        want_ip = str(cfg["lan_ip"])
        want_mask = str(cfg["lan_mask"])
        want_gw = str(cfg["lan_gw"])

        if (
            str(lan.get("smartIp", "")) == "1"
            and cur_ip == want_ip
            and str(lan.get("mask", "")) == want_mask
            and str(lan.get("gateway", "")) == want_gw
        ):
            return {"mode_switched": False, "ip_changed": False}

        try:
            self._write_blocks(
                [("4|1,0,0", {"ip": want_ip, "mask": want_mask, "smartIp": 1, "gateway": want_gw})],
                timeout=8.0,
            )
        except WapError:
            pass
        return {"mode_switched": False, "ip_changed": cur_ip != want_ip}


def connect_backend(host: str, port: int = 80, interface: Optional[str] = None) -> Tuple[Any, Dict[str, Any]]:
    transport = HttpTransport(host=host, port=port, interface=interface)
    for backend_cls in (LuciWapBackend, TddpWapBackend):
        backend = backend_cls(transport)
        info = backend.probe()
        if info:
            return backend, info
    raise WapError(f"No supported TL-WA1201 HTTP management API detected on {host}:{port}")


def inspect_http_banner(
    host: str,
    port: int = 80,
    interface: Optional[str] = None,
    timeout: float = 1.5,
) -> Dict[str, Any]:
    """Inspect HTTP :80 response to distinguish TP-Link UIs from non-WAP devices."""
    transport = HttpTransport(host=host, port=port, interface=interface)
    try:
        status, headers, raw = transport.request("GET", "/", timeout=timeout)
    except WapError:
        return {"http_open": False, "is_tplink_ui": False, "is_other_known": False, "summary": ""}

    body_text = raw[:4096].decode("utf-8", errors="ignore")
    combined = (
        " ".join(f"{k}:{v}" for k, v in headers.items()) + " " + body_text
    ).lower()
    m_title = re.search(r"<title[^>]*>(.*?)</title>", body_text, re.IGNORECASE | re.DOTALL)
    title = re.sub(r"\s+", " ", m_title.group(1)).strip() if m_title else ""
    server = headers.get("server", "").strip()
    summary = title or server or f"HTTP {status}"

    is_other_known = any(
        marker in combined for marker in ("gl-inet", "gl.inet", "hallspeak", "caddy")
    )
    is_tplink_ui = (not is_other_known) and any(
        marker in combined
        for marker in ("tp-link", "tplink", "wa1201", "/webpages/", "stok=", "merproxy", "pharos")
    )
    return {
        "http_open": status > 0,
        "status": status,
        "is_tplink_ui": is_tplink_ui,
        "is_other_known": is_other_known,
        "summary": summary,
    }


def verify_wap_info(
    info: Dict[str, Any],
    *,
    expected_ssid: str,
    expected_channel: int,
    expected_htmode: str,
    expected_isolate: bool,
    expected_ip: str,
) -> None:
    expected = (
        ("mode", "ap"),
        ("wifi_2g_enable", "off"),
        ("wifi_5g_enable", "on"),
        ("ssid_5g", expected_ssid),
        ("channel_5g", str(expected_channel)),
        ("htmode_5g", str(expected_htmode)),
        ("wps_enable", "off"),
        ("portal_enable", "off"),
        ("dhcp_enable", "off"),
        ("isolate_5g", "on" if expected_isolate else "off"),
        ("lan_ip", expected_ip),
    )
    problems = [
        f"{field}={info.get(field)!r} (expected {want!r})"
        for field, want in expected
        if str(info.get(field, "")) != want
    ]
    if problems:
        raise WapError("Post-configuration verification mismatches: " + "; ".join(problems))


def extract_firmware_file(input_path: str, out_dir: str) -> str:
    if not os.path.isfile(input_path):
        raise WapError(f"Firmware file not found: {input_path}")
    if input_path.lower().endswith(".bin"):
        return input_path
    if input_path.lower().endswith(".zip"):
        os.makedirs(out_dir, exist_ok=True)
        with zipfile.ZipFile(input_path, "r") as zf:
            bin_infos = [
                zi for zi in zf.infolist() if zi.filename.lower().endswith(".bin") and not zi.is_dir()
            ]
            if not bin_infos:
                raise WapError(f"No .bin firmware image found inside {input_path}")
            chosen = bin_infos[0]
            if chosen.file_size > MAX_FIRMWARE_BYTES * 2:
                raise WapError(f"Archive entry {chosen.filename!r} exceeds maximum firmware size")
            dest = os.path.join(out_dir, os.path.basename(chosen.filename))
            with zf.open(chosen) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            return dest
    raise WapError(f"Unsupported firmware format (expected .bin or .zip): {input_path}")


def discover_and_cache_firmware(
    hw_major: str,
    region: str,
    protocol: str,
    current_build: str,
    cache_dir: str,
) -> Dict[str, Any]:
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
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        raw_urls = set(
            re.findall(r'https://static\.tp-link\.com/upload/firmware/[^"\'<>]+\.zip', html, re.I)
        )
        for raw_u in raw_urls:
            base = os.path.basename(raw_u)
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
            with open(meta_path, "r", encoding="utf-8") as fp:
                cached_meta = json.load(fp)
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
    with open(bin_path, "rb") as fp:
        sha256 = hashlib.sha256(fp.read()).hexdigest()
    return {
        "status": "ready",
        "build_date": best_build,
        "bin_path": bin_path,
        "sha256": sha256,
        "source_url": best_url,
    }


def validate_firmware_matches_hardware(bin_path: str, hw_major: str) -> None:
    bname = os.path.basename(bin_path).lower()
    size = os.path.getsize(bin_path)
    if size < 500_000 or size > MAX_FIRMWARE_BYTES:
        raise WapError(f"Firmware image size ({size} bytes) is outside valid range")
    m = re.search(r"wa1201[_-]?v(\d+)", bname)
    if m and hw_major and m.group(1) != hw_major:
        raise WapError(
            f"Firmware image '{os.path.basename(bin_path)}' targets hardware v{m.group(1)}, "
            f"but connected WAP is hardware v{hw_major}"
        )
