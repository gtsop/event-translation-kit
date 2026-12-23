"""Unit tests for TP-Link TL-WA1201 HTTP crypto helpers, verification, and firmware matching."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from hardware.wap.wa1201.wa1201_api import (
    WapError,
    aes128_cbc_decrypt_b64,
    aes128_cbc_encrypt_b64,
    extract_firmware_file,
    tddp_security_encode,
    validate_firmware_matches_hardware,
    verify_wap_info,
)


def test_aes128_cbc_roundtrip() -> None:
    key = "1234567890123456"
    iv = "6543210987654321"
    msg = "operation=write&ssid=Hallspeak-Audio&channel=36"
    enc = aes128_cbc_encrypt_b64(msg, key, iv)
    assert aes128_cbc_decrypt_b64(enc, key, iv) == msg


def test_tddp_security_encode_deterministic() -> None:
    tok1 = tddp_security_encode("AdminPass123")
    tok2 = tddp_security_encode("AdminPass123")
    assert tok1 == tok2
    assert len(tok1) == 15
    assert tok1 != tddp_security_encode("DifferentPass123")


def test_extract_firmware_and_hw_validation(tmp_path: Path) -> None:
    zip_path = tmp_path / "TL-WA1201_V2_221011.zip"
    fake_bin_name = "wa1201v2_eu-up-ver1-0-4-P1[20221011-rel54321].bin"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(fake_bin_name, b"\x00" * 600_000)

    out_dir = tmp_path / "extracted"
    out_dir.mkdir()
    extracted = extract_firmware_file(str(zip_path), str(out_dir))
    assert extracted.endswith(fake_bin_name)

    validate_firmware_matches_hardware(extracted, "2")
    with pytest.raises(WapError):
        validate_firmware_matches_hardware(extracted, "3")


def test_verify_wap_info_checks_all_fields() -> None:
    good = {
        "mode": "ap",
        "wifi_2g_enable": "off",
        "wifi_5g_enable": "on",
        "ssid_5g": "Hallspeak-Audio",
        "channel_5g": "36",
        "htmode_5g": "40",
        "wps_enable": "off",
        "portal_enable": "off",
        "dhcp_enable": "off",
        "isolate_5g": "on",
        "lan_ip": "10.10.10.2",
    }
    verify_wap_info(
        good,
        expected_ssid="Hallspeak-Audio",
        expected_channel=36,
        expected_htmode="40",
        expected_isolate=True,
        expected_ip="10.10.10.2",
    )

    bad = dict(good, dhcp_enable="on")
    with pytest.raises(WapError, match="dhcp_enable"):
        verify_wap_info(
            bad,
            expected_ssid="Hallspeak-Audio",
            expected_channel=36,
            expected_htmode="40",
            expected_isolate=True,
            expected_ip="10.10.10.2",
        )
