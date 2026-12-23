#!/usr/bin/env python3
"""Interactive curses TUI for Hallspeak Kit setup and compliance dashboard."""

import curses
import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

C_HEADER = 1
C_OK = 2
C_WARN = 3
C_FAIL = 4
C_INFO = 5
C_BANNER = 6
C_DIM = 7


def safe_addstr(win: Any, y: int, x: int, text: str, attr: int = 0) -> None:
    max_y, max_x = win.getmaxyx()
    if y < 0 or y >= max_y or x >= max_x:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    avail = max_x - x - (1 if y == max_y - 1 else 0)
    if avail <= 0:
        return
    clipped = text[:avail]
    if not clipped:
        return
    try:
        win.addstr(y, x, clipped, attr)
    except curses.error:
        pass


def safe_hline(win: Any, y: int, x: int, ch: str, length: int, attr: int = 0) -> None:
    max_y, max_x = win.getmaxyx()
    if y < 0 or y >= max_y or x >= max_x or length <= 0:
        return
    avail = min(length, max_x - x - (1 if y == max_y - 1 else 0))
    if avail > 0:
        safe_addstr(win, y, x, ch[0] * avail, attr)


def init_colors() -> bool:
    if not curses.has_colors():
        return False
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK
    curses.init_pair(C_HEADER, curses.COLOR_WHITE, curses.COLOR_BLUE)
    curses.init_pair(C_OK, curses.COLOR_GREEN, bg)
    curses.init_pair(C_WARN, curses.COLOR_YELLOW, bg)
    curses.init_pair(C_FAIL, curses.COLOR_RED, bg)
    curses.init_pair(C_INFO, curses.COLOR_CYAN, bg)
    curses.init_pair(C_BANNER, curses.COLOR_BLACK, curses.COLOR_YELLOW)
    curses.init_pair(C_DIM, curses.COLOR_WHITE, bg)
    return True


def state_badge_and_attr(state: str, has_color: bool) -> Tuple[str, int]:
    if state == "READY":
        return "[READY]    ", (curses.color_pair(C_OK) | curses.A_BOLD) if has_color else curses.A_BOLD
    if state == "NEEDS_FIX":
        return "[NEEDS FIX]", (curses.color_pair(C_FAIL) | curses.A_BOLD) if has_color else curses.A_STANDOUT
    if state == "UNPLUGGED":
        return "[UNPLUGGED]", (curses.color_pair(C_WARN) | curses.A_BOLD) if has_color else curses.A_NORMAL
    return "[ATTENTION]", (curses.color_pair(C_WARN) | curses.A_BOLD) if has_color else curses.A_UNDERLINE


def check_badge_and_attr(status: str, has_color: bool) -> Tuple[str, int]:
    if status == "OK":
        return "[OK]  ", (curses.color_pair(C_OK) | curses.A_BOLD) if has_color else curses.A_NORMAL
    if status == "FAIL":
        return "[FAIL]", (curses.color_pair(C_FAIL) | curses.A_BOLD) if has_color else curses.A_BOLD
    if status == "WARN":
        return "[WARN]", (curses.color_pair(C_WARN) | curses.A_BOLD) if has_color else curses.A_UNDERLINE
    return "[INFO]", (curses.color_pair(C_INFO)) if has_color else curses.A_DIM


def fetch_status_data() -> Dict[str, Any]:
    cmd = [
        "bash",
        "-c",
        f'source "{SCRIPT_DIR}/lib/checks.sh" && collect_all_checks_json',
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "Failed to collect hardware checks")
    return json.loads(proc.stdout)


def draw_Scanning_screen(stdscr: Any, message: str, has_color: bool) -> None:
    stdscr.erase()
    max_y, max_x = stdscr.getmaxyx()
    hdr_attr = (curses.color_pair(C_HEADER) | curses.A_BOLD) if has_color else curses.A_REVERSE
    safe_addstr(stdscr, 0, 0, " Hallspeak Kit Setup & Check Dashboard".ljust(max_x), hdr_attr)
    mid_y = max(2, max_y // 2)
    msg = f"[*] {message}"
    mid_x = max(2, (max_x - len(msg)) // 2)
    safe_addstr(stdscr, mid_y, mid_x, msg, curses.A_BOLD)
    stdscr.refresh()


def run_in_terminal(stdscr: Any, title: str, commands: List[List[str]], pause_always: bool = False) -> int:
    curses.def_prog_mode()
    curses.endwin()
    rc = 0
    try:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()
        print("=" * 76)
        print(f"  {title}")
        print("=" * 76)
        print()
        for cmd in commands:
            res = subprocess.run(cmd, check=False)
            if res.returncode != 0:
                rc = res.returncode
                break
        print()
        if rc != 0:
            print(f"[!] Command exited with status {rc}.")
            input("Press Enter to return to the dashboard...")
        elif pause_always:
            input("Press Enter to return to the dashboard...")
        else:
            input("Done. Press Enter to return to the dashboard and re-verify...")
    except KeyboardInterrupt:
        print("\nInterrupted.")
        input("Press Enter to return to the dashboard...")
        rc = 130
    finally:
        curses.reset_prog_mode()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        stdscr.clear()
        stdscr.refresh()
    return rc


def build_fix_commands(role: Dict[str, Any]) -> Tuple[str, List[List[str]]]:
    cat = role["category"]
    name = f"{role['label']} ({role['model_name']})"
    if cat == "laptop":
        need_install = any(
            c["status"] == "FAIL" and c["name"] in ("Docker Engine & Compose", "Container images")
            for c in role.get("checks", [])
        )
        if need_install:
            return (
                f"Provisioning {name}: install.sh + harden.sh",
                [
                    [os.path.join(SCRIPT_DIR, "install.sh"), "--yes"],
                    [os.path.join(SCRIPT_DIR, "harden.sh"), "--yes"],
                ],
            )
        return (
            f"Converging {name}: harden.sh",
            [[os.path.join(SCRIPT_DIR, "harden.sh"), "--yes"]],
        )
    if cat == "router":
        return (
            f"Configuring {name}: configure-router.sh",
            [[os.path.join(SCRIPT_DIR, "configure-router.sh"), "--yes"]],
        )
    if cat == "wap":
        return (
            f"Configuring {name}: configure-wap.sh",
            [[os.path.join(SCRIPT_DIR, "configure-wap.sh"), "--yes"]],
        )
    if cat == "switch":
        return (
            f"Switch Setup & Labels for {name}",
            [[os.path.join(SCRIPT_DIR, "configure-switch.sh"), "--yes", "--interactive"]],
        )
    return (f"Check {name}", [])


def confirm_modal(stdscr: Any, prompt: str, default_yes: bool, has_color: bool) -> bool:
    max_y, max_x = stdscr.getmaxyx()
    suffix = " [Y/n] " if default_yes else " [y/N] "
    full = f" {prompt}{suffix}"
    banner_attr = (curses.color_pair(C_BANNER) | curses.A_BOLD) if has_color else curses.A_REVERSE
    y = max(2, max_y - 3)
    safe_addstr(stdscr, y, 0, full.ljust(max_x), banner_attr)
    stdscr.refresh()
    while True:
        ch = stdscr.getch()
        if ch in (ord("y"), ord("Y")):
            return True
        if ch in (ord("n"), ord("N"), 27):
            return False
        if ch in (10, 13, curses.KEY_ENTER):
            return default_yes


def choose_reset_target_modal(stdscr: Any, has_color: bool) -> Optional[str]:
    max_y, max_x = stdscr.getmaxyx()
    full = " Factory-reset which device?  [r] Router   [w] WAP   [Esc] Cancel "
    banner_attr = (curses.color_pair(C_BANNER) | curses.A_BOLD) if has_color else curses.A_REVERSE
    y = max(2, max_y - 3)
    safe_addstr(stdscr, y, 0, full.ljust(max_x), banner_attr)
    stdscr.refresh()
    while True:
        ch = stdscr.getch()
        if ch in (ord("r"), ord("R")):
            return "router"
        if ch in (ord("w"), ord("W")):
            return "wap"
        if ch in (27, ord("n"), ord("N"), ord("q"), ord("Q")):
            return None


def hardware_selector_modal(stdscr: Any, data: Dict[str, Any], allow_cancel: bool, has_color: bool) -> bool:
    roles = data["roles"]
    selections: List[int] = []
    for role in roles:
        drivers = role["supported_drivers"]
        idx = 0
        for i, d in enumerate(drivers):
            if d["id"] == role["model_id"]:
                idx = i
                break
        selections.append(idx)

    cursor = 0
    hdr_attr = (curses.color_pair(C_HEADER) | curses.A_BOLD) if has_color else curses.A_REVERSE
    ok_attr = (curses.color_pair(C_OK) | curses.A_BOLD) if has_color else curses.A_BOLD

    while True:
        stdscr.erase()
        max_y, max_x = stdscr.getmaxyx()
        safe_addstr(
            stdscr,
            0,
            0,
            " Select Kit Hardware Models".ljust(max_x),
            hdr_attr,
        )
        safe_addstr(
            stdscr,
            2,
            2,
            "Use Up/Down to choose a role, Left/Right to pick a supported model, Enter to save.",
            curses.A_BOLD,
        )
        safe_hline(stdscr, 3, 2, "-", max_x - 4)

        for i, role in enumerate(roles):
            y = 5 + i * 3
            drivers = role["supported_drivers"]
            cur_drv = drivers[selections[i]] if drivers else {"id": role["model_id"], "name": role["model_name"]}
            is_sel = i == cursor
            prefix = "> " if is_sel else "  "
            row_attr = curses.A_REVERSE | curses.A_BOLD if is_sel else curses.A_BOLD
            line = f"{prefix}{role['label']:<10}  <  {cur_drv['name']} [{cur_drv['id']}]  >   ({len(drivers)} supported)"
            safe_addstr(stdscr, y, 2, line.ljust(min(max_x - 4, 74)), row_attr)

        footer = " [Enter] Save hardware profile"
        if allow_cancel:
            footer += "   [Esc] Cancel"
        safe_hline(stdscr, max_y - 2, 0, "-", max_x)
        safe_addstr(stdscr, max_y - 1, 0, footer.ljust(max_x), ok_attr)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (curses.KEY_UP, ord("k")):
            cursor = (cursor - 1) % len(roles)
        elif ch in (curses.KEY_DOWN, ord("j"), 9):
            cursor = (cursor + 1) % len(roles)
        elif ch in (curses.KEY_LEFT, ord("h")):
            drv_len = max(1, len(roles[cursor]["supported_drivers"]))
            selections[cursor] = (selections[cursor] - 1) % drv_len
        elif ch in (curses.KEY_RIGHT, ord("l"), ord(" ")):
            drv_len = max(1, len(roles[cursor]["supported_drivers"]))
            selections[cursor] = (selections[cursor] + 1) % drv_len
        elif ch == 27 and allow_cancel:
            return False
        elif ch in (10, 13, curses.KEY_ENTER):
            chosen_args = [os.path.join(SCRIPT_DIR, "kit.sh"), "--select-only", "--yes"]
            for i, role in enumerate(roles):
                drivers = role["supported_drivers"]
                drv_id = drivers[selections[i]]["id"] if drivers else role["model_id"]
                chosen_args.extend([f"--{role['category']}", drv_id])
            subprocess.run(chosen_args, capture_output=True, check=False)
            return True


def render_dashboard(
    stdscr: Any,
    data: Dict[str, Any],
    selected_idx: int,
    detail_scroll: int,
    status_msg: str,
    has_color: bool,
) -> int:
    stdscr.erase()
    max_y, max_x = stdscr.getmaxyx()
    roles = data["roles"]

    ready_count = sum(1 for r in roles if r["state"] == "READY")
    hdr_attr = (curses.color_pair(C_HEADER) | curses.A_BOLD) if has_color else curses.A_REVERSE
    mode_tag = "" if data.get("is_root") else " [READ-ONLY: run with sudo to fix]"
    right_summary = f"{ready_count}/{len(roles)} READY "
    left_title = f" Hallspeak Kit Setup & Status Dashboard{mode_tag}"
    pad = max(1, max_x - len(left_title) - len(right_summary))
    header_line = left_title + (" " * pad) + right_summary
    safe_addstr(stdscr, 0, 0, header_line[:max_x].ljust(max_x), hdr_attr)

    safe_addstr(stdscr, 2, 2, "Hardware Status (Up/Down or 1-4 to inspect):", curses.A_BOLD)
    for idx, role in enumerate(roles):
        y = 3 + idx
        badge, b_attr = state_badge_and_attr(role["state"], has_color)
        is_sel = idx == selected_idx
        marker = ">" if is_sel else " "
        left = f" {marker} [{idx + 1}] {role['label']:<7} {role['model_name']:<24} "
        if is_sel:
            safe_addstr(stdscr, y, 1, left, curses.A_REVERSE | curses.A_BOLD)
            safe_addstr(stdscr, y, 1 + len(left), badge, b_attr | curses.A_REVERSE)
            rem_x = 1 + len(left) + len(badge)
            summary = f"  {role['summary']}"
            safe_addstr(stdscr, y, rem_x, summary.ljust(max(0, max_x - rem_x - 1)), curses.A_REVERSE)
        else:
            safe_addstr(stdscr, y, 1, left, curses.A_BOLD if idx == selected_idx else curses.A_NORMAL)
            safe_addstr(stdscr, y, 1 + len(left), badge, b_attr)
            rem_x = 1 + len(left) + len(badge)
            safe_addstr(stdscr, y, rem_x, f"  {role['summary']}")

    sep_y = 8
    safe_hline(stdscr, sep_y, 1, "-", max_x - 2)

    cur_role = roles[selected_idx]
    checks = cur_role.get("checks", [])
    fix_hint = " (press [f] or [Enter] to auto-fix/configure)" if cur_role.get("fixable") else " (press [f] to re-run setup)"
    detail_title = f"Checks for {cur_role['label']}: {cur_role['model_name']} [{cur_role['model_id']}]{fix_hint}"
    safe_addstr(stdscr, sep_y + 1, 2, detail_title, curses.A_BOLD)

    list_start_y = sep_y + 2
    footer_lines = 3
    list_end_y = max(list_start_y + 1, max_y - footer_lines)
    visible_rows = max(1, list_end_y - list_start_y)
    max_scroll = max(0, len(checks) - visible_rows)
    detail_scroll = max(0, min(detail_scroll, max_scroll))

    for row_offset, check in enumerate(checks[detail_scroll : detail_scroll + visible_rows]):
        y = list_start_y + row_offset
        c_badge, c_attr = check_badge_and_attr(check["status"], has_color)
        safe_addstr(stdscr, y, 3, c_badge, c_attr)
        name_col = f" {check['name']:<26} "
        safe_addstr(stdscr, y, 3 + len(c_badge), name_col, curses.A_BOLD)
        detail_x = 3 + len(c_badge) + len(name_col)
        safe_addstr(stdscr, y, detail_x, check["detail"])

    if max_scroll > 0:
        scroll_note = f"[{detail_scroll + 1}-{min(len(checks), detail_scroll + visible_rows)}/{len(checks)} PgUp/PgDn]"
        safe_addstr(stdscr, sep_y + 1, max(2, max_x - len(scroll_note) - 2), scroll_note, curses.A_DIM)

    safe_hline(stdscr, max_y - 3, 0, "-", max_x)
    if status_msg:
        info_attr = (curses.color_pair(C_INFO) | curses.A_BOLD) if has_color else curses.A_BOLD
        safe_addstr(stdscr, max_y - 2, 1, status_msg, info_attr)
    else:
        keys1 = " [f/Enter] Fix/Setup selected   [a] Fix ALL out-of-state   [r] Re-scan   [h] Models"
        safe_addstr(stdscr, max_y - 2, 0, keys1, curses.A_BOLD)

    keys2 = " [w] Toggle Laptop Wi-Fi   [x] Factory-reset Router/WAP   [o] Open /admin   [q] Quit"
    safe_addstr(stdscr, max_y - 1, 0, keys2.ljust(max_x), hdr_attr)
    stdscr.refresh()
    return detail_scroll


def toggle_wifi_action(stdscr: Any) -> None:
    proc = subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True, check=False)
    currently_on = proc.stdout.strip() == "enabled"
    arg = "--off" if currently_on else "on"
    title = "Locking down Laptop Wi-Fi (--off)" if currently_on else "Enabling Laptop Wi-Fi (on)"
    run_in_terminal(stdscr, title, [[os.path.join(SCRIPT_DIR, "enable-wifi-debug.sh"), arg]])


def open_admin_action() -> str:
    subprocess.Popen(
        [os.path.join(SCRIPT_DIR, "open-admin.sh")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return "Launched Firefox on Hallspeak /admin."


def main_curses(stdscr: Any) -> int:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    stdscr.keypad(True)
    has_color = init_colors()

    draw_Scanning_screen(stdscr, "Scanning laptop, router, WAP, and switch status...", has_color)
    data = fetch_status_data()

    if not data.get("has_profile") and data.get("is_root"):
        hardware_selector_modal(stdscr, data, allow_cancel=False, has_color=has_color)
        draw_Scanning_screen(stdscr, "Scanning status for selected hardware profile...", has_color)
        data = fetch_status_data()

    selected_idx = 0
    detail_scroll = 0
    status_msg = ""
    prompted_auto_fix = False

    for i, r in enumerate(data["roles"]):
        if r["state"] != "READY":
            selected_idx = i
            break

    while True:
        detail_scroll = render_dashboard(
            stdscr, data, selected_idx, detail_scroll, status_msg, has_color
        )
        status_msg = ""

        # Immediately after initial scan, prompt to auto-fix any out-of-state hardware.
        if not prompted_auto_fix and data.get("is_root"):
            prompted_auto_fix = True
            fixable_roles = [r for r in data["roles"] if r.get("fixable")]
            if fixable_roles:
                names = ", ".join(r["label"] for r in fixable_roles)
                if confirm_modal(
                    stdscr,
                    f"Out-of-state setup detected ({names}). Automatically fix now?",
                    default_yes=True,
                    has_color=has_color,
                ):
                    for role in fixable_roles:
                        title, cmds = build_fix_commands(role)
                        if cmds:
                            rc = run_in_terminal(stdscr, title, cmds)
                            if rc != 0:
                                break
                    draw_Scanning_screen(stdscr, "Re-scanning all hardware checks...", has_color)
                    data = fetch_status_data()
                    continue
                detail_scroll = render_dashboard(
                    stdscr, data, selected_idx, detail_scroll, status_msg, has_color
                )

        ch = stdscr.getch()
        if ch in (ord("q"), ord("Q")):
            return 0
        if ch == curses.KEY_RESIZE:
            continue
        if ch in (curses.KEY_UP, ord("k")):
            selected_idx = (selected_idx - 1) % len(data["roles"])
            detail_scroll = 0
        elif ch in (curses.KEY_DOWN, ord("j")):
            selected_idx = (selected_idx + 1) % len(data["roles"])
            detail_scroll = 0
        elif ch in (ord("1"), ord("2"), ord("3"), ord("4")):
            idx = ch - ord("1")
            if 0 <= idx < len(data["roles"]):
                selected_idx = idx
                detail_scroll = 0
        elif ch in (curses.KEY_PPAGE, ord("[")):
            detail_scroll = max(0, detail_scroll - 5)
        elif ch in (curses.KEY_NPAGE, ord("]")):
            detail_scroll += 5
        elif ch in (ord("r"), ord("R")):
            draw_Scanning_screen(stdscr, "Refreshing laptop, router, WAP, and switch status...", has_color)
            data = fetch_status_data()
            status_msg = "Status refreshed."
        elif ch in (ord("o"), ord("O")):
            status_msg = open_admin_action()
        elif ch in (ord("h"), ord("H")):
            if not data.get("is_root"):
                status_msg = "Re-run with sudo to save hardware model changes."
                continue
            if hardware_selector_modal(stdscr, data, allow_cancel=True, has_color=has_color):
                draw_Scanning_screen(stdscr, "Scanning status for updated hardware profile...", has_color)
                data = fetch_status_data()
                status_msg = "Saved hardware profile."
        elif ch in (ord("w"), ord("W")):
            if not data.get("is_root"):
                status_msg = "Re-run with sudo to toggle laptop Wi-Fi."
                continue
            toggle_wifi_action(stdscr)
            draw_Scanning_screen(stdscr, "Refreshing status...", has_color)
            data = fetch_status_data()
        elif ch in (ord("x"), ord("X")):
            if not data.get("is_root"):
                status_msg = "Re-run with sudo to factory-reset and configure hardware."
                continue
            cur_cat = data["roles"][selected_idx]["category"]
            target_cat: Optional[str] = cur_cat if cur_cat in ("router", "wap") else choose_reset_target_modal(stdscr, has_color)
            if not target_cat:
                continue
            target_role = next((r for r in data["roles"] if r["category"] == target_cat), None)
            t_name = target_role["model_name"] if target_role else target_cat.upper()
            script_name = "configure-router.sh" if target_cat == "router" else "configure-wap.sh"
            if confirm_modal(
                stdscr,
                f"Factory-wipe and reconfigure {t_name}?",
                default_yes=False,
                has_color=has_color,
            ):
                run_in_terminal(
                    stdscr,
                    f"Factory-resetting & configuring {t_name}",
                    [[os.path.join(SCRIPT_DIR, script_name), "--yes", "--reset"]],
                )
                draw_Scanning_screen(stdscr, "Refreshing status...", has_color)
                data = fetch_status_data()
        elif ch in (ord("a"), ord("A")):
            if not data.get("is_root"):
                status_msg = "Re-run with sudo to apply fixes."
                continue
            fixable_roles = [r for r in data["roles"] if r.get("fixable")]
            if not fixable_roles:
                status_msg = "Nothing is flagged out-of-state; select any row and press [f] to re-run its setup."
                continue
            names = ", ".join(r["label"] for r in fixable_roles)
            if confirm_modal(
                stdscr,
                f"Run automated setup/fix for: {names}?",
                default_yes=True,
                has_color=has_color,
            ):
                for role in fixable_roles:
                    title, cmds = build_fix_commands(role)
                    if cmds:
                        rc = run_in_terminal(stdscr, title, cmds)
                        if rc != 0:
                            break
                draw_Scanning_screen(stdscr, "Re-scanning all hardware checks...", has_color)
                data = fetch_status_data()
        elif ch in (ord("f"), ord("F"), 10, 13, curses.KEY_ENTER):
            if not data.get("is_root"):
                status_msg = "Re-run with sudo to configure or fix hardware."
                continue
            role = data["roles"][selected_idx]
            if not role.get("fixable") and role["state"] == "READY":
                if not confirm_modal(
                    stdscr,
                    f"{role['label']} is already READY. Re-run its setup/convergence anyway?",
                    default_yes=False,
                    has_color=has_color,
                ):
                    continue
            title, cmds = build_fix_commands(role)
            if cmds:
                run_in_terminal(stdscr, title, cmds)
                draw_Scanning_screen(stdscr, "Re-scanning status...", has_color)
                data = fetch_status_data()


def main() -> int:
    try:
        return curses.wrapper(main_curses)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
