#!/usr/bin/env python3
"""ldo — linux.do 只读命令行工具（Discourse JSON API）。

设计依据见 research/fluxdo-notes.md：端点与请求头对齐第三方客户端
fluxdo 的实现，全是 Discourse 标准只读 GET 端点。不做登录、不做写操作。

鉴权（可选，读登录可见内容时才需要）：
  --cookie-file PATH        cookie 文件（600 权限），三种格式均可：
                            整段 Cookie 头字符串 / key=value 逐行 / Netscape cookies.txt
  环境变量 LINUXDO_COOKIE_FILE   同上，文件路径
  环境变量 LINUXDO_COOKIE        整段 Cookie 头字符串
  默认自动尝试 ~/.config/linux-do/cookie.txt（存在才用）
  --from-browser BROWSER    直接从本机浏览器提取 cookie（面向用户在自己 Mac 上跑）：
                            ego / chrome / edge / brave / chromium / arc / firefox / auto。
                            只读指定的那一个浏览器，绝不跨浏览器合并；同一浏览器内
                            扫描全部 profile，选真正含 _t 的那个；多个 profile 都有 _t
                            时优先选能通过 whoami 验证的。auto 按
                            ego→chrome→edge→brave→chromium→arc→firefox 取第一个找到 _t 的
                            （ego 是用户的多开主力浏览器 Ego Lite，排第一）。
                            Safari 的 cookie 格式不同且需完全磁盘访问权限，不支持。
  --save-cookie             配合 --from-browser：把提取到的 cookie 写回
                            ~/.config/linux-do/cookie.txt（600 权限），之后可脱离浏览器复用。
  --from-browser 提取成功后，stderr 会打印本次实际发送的 cookie 名字列表
  （只有名字，绝不打印值），方便一眼确认 cf_clearance 在不在。
  --user-agent <字符串>     覆盖默认 UA。cf_clearance 与签发它的 UA 绑定，
                            被 CF 拦时应填导出 cookie 的那个浏览器的真实 UA。
  --impersonate             可选开关：请求改走 curl_cffi（需另行
                            python3 -m pip install curl_cffi），模拟 Chrome 的
                            TLS 指纹，让本机脚本客户端的指纹与浏览器一致、
                            复用用户自己的登录态。默认不启用，仍走标准库 urllib
                            保持零依赖；没装 curl_cffi 时明确报错，不静默降级。
凭据只从外部读，绝不写进本文件或任何输出；cookie 值也从不打印。

输出：默认 JSON（便于脚本消费）；--human 人类可读；--raw 原样输出 API JSON。
退出码：0 成功；1 一般错误；2 参数错误；3 被 Cloudflare 挑战；4 限流 429；5 需要登录（401/403 且非 CF）。
"""

import argparse
import gzip
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

BASE_DEFAULT = "https://linux.do"
# 与 fluxdo 默认降级 UA 对齐（Chrome 131, Linux 桌面）。带 cookie 时 UA 要与
# 导出 cookie 的浏览器尽量一致，否则 cf_clearance 可能失效。
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_COOKIE_FILE = os.path.expanduser("~/.config/linux-do/cookie.txt")


# ---------- cookie 读取 ----------

def parse_cookie_text(text):
    """把 cookie 文件内容解析成 Cookie 头字符串。支持三种格式。"""
    text = text.strip()
    if not text:
        return ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    # Netscape cookies.txt：制表符分隔 7 列，域名开头
    if lines and all("\t" in ln for ln in lines if not ln.startswith("#")):
        pairs = []
        for ln in lines:
            if ln.startswith("#") or "\t" not in ln:
                continue
            parts = ln.split("\t")
            if len(parts) >= 7:
                pairs.append(f"{parts[5]}={parts[6]}")
        return "; ".join(pairs)
    # 整段就是 Cookie 头（含 "; "）
    if "; " in text or ("=" in text and "\n" not in text):
        return text.replace("\n", " ")
    # 逐行 key=value
    pairs = []
    for ln in lines:
        if ln.startswith("#"):
            continue
        if "=" in ln:
            pairs.append(ln.strip())
    return "; ".join(pairs)


def load_cookie(args):
    if getattr(args, "from_browser", None):
        return extract_from_browser(args)
    path = args.cookie_file or os.environ.get("LINUXDO_COOKIE_FILE")
    if path:
        with open(path, "r", encoding="utf-8") as f:
            return parse_cookie_text(f.read()), f"file:{path}"
    env_cookie = os.environ.get("LINUXDO_COOKIE")
    if env_cookie:
        return parse_cookie_text(env_cookie), "env:LINUXDO_COOKIE"
    if os.path.exists(DEFAULT_COOKIE_FILE):
        with open(DEFAULT_COOKIE_FILE, "r", encoding="utf-8") as f:
            return parse_cookie_text(f.read()), f"file:{DEFAULT_COOKIE_FILE}"
    return "", "none"


# ---------- 从本机浏览器提取 cookie（面向用户在自己 Mac 上跑） ----------
#
# 原则：只读用户指定的那一个浏览器，绝不跨浏览器合并 cookie；同一浏览器内
# 扫描全部 profile（Chromium 系的 Default / Profile *、Firefox 的各 profile），
# 选真正含 _t 的那个 profile，而不是盲目读 Default。多个 profile 都有 _t 时，
# 逐个拿 /session/current.json 做 whoami 探测，优先用能通过的。全程不打印
# cookie 值，只在 stderr 注明实际用了哪个浏览器 + 哪个 profile。

# Chromium 系配置表（数据驱动）：目录名和钥匙串服务名都给候选列表，逐个探测，
# 哪个存在用哪个。Ego Lite 是用户的多开主力浏览器，其主目录 / 主服务名已查实
# 写死在候选第一位，其余大小写与命名变体只作兜底；全部落空时报错会列出试过的
# 每一个路径和服务名，方便用户对照自己机器上的实际目录回报。
CHROMIUM_BROWSERS = {
    "ego": {
        "label": "Ego Lite",
        # 已查实（ego-browser-ops 手册 + SweetCookieKit 文档互证）：数据在厂商
        # 目录 Citro Labs 下，主目录是「Citro Labs/ego lite」；其余是兜底候选。
        "mac_dirs": ["Citro Labs/ego lite", "Ego Lite", "Ego", "ego-lite",
                     "EgoLite", "Ego Browser"],
        # 已查实：钥匙串 service 是小写的「ego safe storage」、account 是「ego」；
        # 其余大小写变体是兜底。
        "services": ["ego safe storage", "ego Safe Storage", "Ego Safe Storage",
                     "Ego Lite Safe Storage", "EgoLite Safe Storage"],
        "accounts": ["ego"],
        "linux_dirs": ["Ego Lite", "ego-lite", "EgoLite", "Ego"],
        # profile 不是 Chrome 的 Default/Profile N 命名：数据目录下每个
        # <profileId>/ 子目录就是一个 profile，Cookies 直接在其根下。
        "profile_mode": "any",
    },
    "chrome": {
        "label": "Google Chrome",
        "mac_dirs": ["Google/Chrome"],
        "services": ["Chrome Safe Storage"],
        "linux_dirs": ["google-chrome"],
    },
    "edge": {
        "label": "Microsoft Edge",
        "mac_dirs": ["Microsoft Edge"],
        "services": ["Microsoft Edge Safe Storage"],
        "linux_dirs": ["microsoft-edge"],
    },
    "brave": {
        "label": "Brave",
        "mac_dirs": ["BraveSoftware/Brave-Browser"],
        "services": ["Brave Safe Storage"],
        "linux_dirs": ["BraveSoftware/Brave-Browser"],
    },
    "chromium": {
        "label": "Chromium",
        "mac_dirs": ["Chromium"],
        "services": ["Chromium Safe Storage"],
        "linux_dirs": ["chromium"],
    },
    "arc": {
        "label": "Arc",
        "mac_dirs": ["Arc/User Data"],
        "services": ["Arc Safe Storage"],
        "linux_dirs": [],
    },
}
BROWSER_AUTO_ORDER = ["ego", "chrome", "edge", "brave", "chromium", "arc", "firefox"]
BROWSER_LABELS = {k: v["label"] for k, v in CHROMIUM_BROWSERS.items()}
BROWSER_LABELS["firefox"] = "Firefox"


def _host_matches(host_key, domain):
    h = (host_key or "").lstrip(".")
    return h == domain or h.endswith("." + domain)


def _copy_sqlite(path):
    """浏览器运行中时 DB 可能被锁：先复制到临时文件再读（连 -wal/-shm 一起）。"""
    fd, tmp = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    shutil.copyfile(path, tmp)
    for suffix in ("-wal", "-shm"):
        if os.path.exists(path + suffix):
            shutil.copyfile(path + suffix, tmp + suffix)
    return tmp


def _query_sqlite_copy(db_path, query):
    tmp = _copy_sqlite(db_path)
    try:
        con = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        try:
            return con.execute(query).fetchall()
        finally:
            con.close()
    finally:
        for p in (tmp, tmp + "-wal", tmp + "-shm"):
            if os.path.exists(p):
                os.unlink(p)


def _profile_sort_key(name):
    if name == "Default":
        return (0, 0, "")
    m = re.fullmatch(r"Profile (\d+)", name or "")
    if m:
        return (1, int(m.group(1)), "")
    return (2, 0, name or "")


# ----- Firefox：cookies.sqlite 里是明文 -----

def firefox_profile_dbs():
    """返回 (profile 库列表, 试过的位置列表)。后者用于找不到时报错对照。"""
    bases = [
        os.path.expanduser("~/Library/Application Support/Firefox/Profiles"),
        os.path.expanduser("~/.mozilla/firefox/Profiles"),
        os.path.expanduser("~/.mozilla/firefox"),
    ]
    out, seen, tried = [], set(), []
    for base in bases:
        if not os.path.isdir(base):
            tried.append(f"目录（不存在）{base}")
            continue
        for name in sorted(os.listdir(base)):
            db = os.path.join(base, name, "cookies.sqlite")
            if os.path.isfile(db):
                tried.append(f"cookie 库 {db}")
                if db not in seen:
                    seen.add(db)
                    out.append((name, db))
    return out, tried


def read_firefox_profile(db_path, domain):
    rows = _query_sqlite_copy(
        db_path, "SELECT host, name, value FROM moz_cookies")
    cookies = {}
    for host, name, value in rows:
        if _host_matches(host, domain):
            cookies[name] = value
    return cookies


# ----- Chromium 系：encrypted_value 是 v10 AES-128-CBC，密钥在 macOS 钥匙串 -----

def chromium_profile_dbs(name):
    """按配置表的候选目录逐个探测，返回 (profile 库列表, 试过的位置列表)。"""
    spec = CHROMIUM_BROWSERS[name]
    bases = [os.path.expanduser("~/Library/Application Support/" + d)
             for d in spec["mac_dirs"]]
    bases += [os.path.expanduser("~/.config/" + d) for d in spec["linux_dirs"]]
    out, tried = [], []
    any_mode = CHROMIUM_BROWSERS[name].get("profile_mode") == "any"
    for base in bases:
        if not os.path.isdir(base):
            tried.append(f"目录（不存在）{base}")
            continue
        if any_mode:
            # 如 Ego Lite：枚举全部子目录，含 Cookies 文件的都算一个 profile
            profiles = sorted(
                e for e in os.listdir(base)
                if os.path.isdir(os.path.join(base, e)))
        else:
            profiles = sorted(
                (e for e in os.listdir(base)
                 if e == "Default" or e.startswith("Profile ")),
                key=_profile_sort_key)
        # Ego 的 Cookies 在 profile 根下优先；标准 Chromium 系是 Network/ 优先
        rels = (("Cookies", os.path.join("Network", "Cookies")) if any_mode
                else (os.path.join("Network", "Cookies"), "Cookies"))
        for prof in profiles:
            for rel in rels:
                db = os.path.join(base, prof, rel)
                if os.path.isfile(db):
                    tried.append(f"cookie 库 {db}")
                    out.append((prof, db))
                    break
    return out, tried


def chromium_keychain_password(services, accounts=()):
    """按候选服务名逐个试，返回第一个取到的钥匙串密码。
    先只按 service 试一轮，再按 service+account 组合试一轮（如 Ego 的
    service「ego safe storage」+ account「ego」）。"""
    if sys.platform != "darwin":
        raise LdoError(
            "Chromium 系 cookie 解密依赖 macOS 钥匙串（security 命令取 "
            f"「{services[0]}」等 Safe Storage 密码），当前平台是 {sys.platform}，"
            "读不了。这个功能是给用户在自己 Mac 上跑用的；"
            "在服务器上请改用 --cookie-file 传 cookie 文件。")
    attempts = [(s, None) for s in services]
    attempts += [(s, a) for s in services for a in accounts]
    for service, account in attempts:
        cmd = ["security", "find-generic-password", "-w", "-s", service]
        if account:
            cmd += ["-a", account]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise LdoError(f"调用 security 读取钥匙串失败：{e}")
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    raise LdoError(
        "钥匙串里逐个试过这些 Safe Storage 服务名都没取到密码："
        + "、".join(services)
        + "。首次读取时 macOS 会弹窗询问是否允许终端访问钥匙串，请点「允许」；"
          "若仍失败，确认该浏览器装在本机且登录过 linux.do。若你机器上的服务名"
          "不在上面这份候选里，把实际名字回报给开发者补进配置表。")


def chromium_derive_key(password):
    return hashlib.pbkdf2_hmac(
        "sha1", password.encode("utf-8"), b"saltysalt", 1003, dklen=16)


def chromium_decrypt_value(encrypted, key):
    """解密一个 v10/v11 encrypted_value。key 是派生好的 16 字节密钥。"""
    if not encrypted:
        return ""
    if encrypted[:3] in (b"v10", b"v11"):
        encrypted = encrypted[3:]
    if not encrypted:
        return ""
    iv = b" " * 16  # Chromium macOS 约定：IV 是 16 个空格字节
    try:
        r = subprocess.run(
            ["openssl", "enc", "-d", "-aes-128-cbc", "-K", key.hex(), "-iv", iv.hex()],
            input=encrypted, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise LdoError(f"调用 openssl 解密 cookie 失败：{e}")
    if r.returncode != 0:
        raise LdoError("openssl 解密 cookie 失败："
                       + r.stderr.decode("utf-8", errors="replace")[:200])
    plain = r.stdout
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        # 新版 Chrome 在明文前拼了 32 字节的域名 SHA256 哈希，去掉再解
        return plain[32:].decode("utf-8", errors="replace")


def read_chromium_profile(db_path, domain, key_holder):
    """key_holder 是 dict（含候选 services），钥匙串密码只在确实有加密值要解时取一次。"""
    rows = _query_sqlite_copy(
        db_path, "SELECT host_key, name, value, encrypted_value FROM cookies")
    cookies = {}
    for host_key, name, value, encrypted in rows:
        if not _host_matches(host_key, domain):
            continue
        if value:
            cookies[name] = value
        elif encrypted:
            if "key" not in key_holder:
                key_holder["key"] = chromium_derive_key(
                    chromium_keychain_password(key_holder["services"],
                                               key_holder.get("accounts", ())))
            cookies[name] = chromium_decrypt_value(encrypted, key_holder["key"])
    return cookies


# ----- 扫描 + 选择 -----

def collect_candidates(name, domain):
    """扫描一个浏览器的全部 profile，返回 (含 _t 的候选列表, 试过的位置列表)。
    候选每项：{browser, label, profile, cookies}。"""
    candidates = []
    if name == "firefox":
        dbs, tried = firefox_profile_dbs()
        for prof, db in dbs:
            try:
                cookies = read_firefox_profile(db, domain)
            except (sqlite3.Error, OSError):
                continue
            if "_t" in cookies:
                candidates.append({"browser": name, "label": "Firefox",
                                   "profile": prof, "cookies": cookies})
        return candidates, tried
    spec = CHROMIUM_BROWSERS[name]
    dbs, tried = chromium_profile_dbs(name)
    key_holder = {"services": spec["services"],
                  "accounts": spec.get("accounts", ())}
    for prof, db in dbs:
        try:
            cookies = read_chromium_profile(db, domain, key_holder)
        except sqlite3.Error:
            continue
        if "_t" in cookies:
            candidates.append({"browser": name, "label": spec["label"],
                               "profile": prof, "cookies": cookies})
    return candidates, tried


def _cookies_header(cookies):
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def pick_candidate(args, candidates):
    """多个 profile 都有 _t 时，逐个 whoami 探测，优先用能通过的。"""
    if len(candidates) == 1:
        return candidates[0]
    for c in candidates:
        try:
            data = _fetch(args, "/session/current.json",
                          _cookies_header(c["cookies"]))
        except LdoError:
            continue
        if data.get("current_user"):
            print(f"提示：多个 profile 都含 _t，已选用通过 whoami 验证的 "
                  f"{c['label']} / {c['profile']}。", file=sys.stderr)
            return c
    print("提示：多个 profile 都含 _t 但都没通过 whoami 验证，"
          f"使用第一个（{candidates[0]['label']} / {candidates[0]['profile']}）。",
          file=sys.stderr)
    return candidates[0]


def save_cookie_file(header):
    d = os.path.dirname(DEFAULT_COOKIE_FILE)
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    with open(DEFAULT_COOKIE_FILE, "w", encoding="utf-8") as f:
        f.write(header + "\n")
    os.chmod(DEFAULT_COOKIE_FILE, 0o600)
    print(f"cookie 已保存到 {DEFAULT_COOKIE_FILE}（权限 600），"
          "之后不带 --from-browser 也能直接复用。", file=sys.stderr)


def extract_from_browser(args):
    """按 --from-browser 从本机浏览器提取 cookie，返回 (header, source)。
    只读被指定的那一个浏览器；auto 时按固定顺序取第一个找到 _t 的，绝不合并。"""
    if args.from_browser == "safari":
        raise LdoError(
            "Safari 不支持：它的 cookie 存在二进制 Cookies.binarycookies 里，"
            "且读取需要给终端开「完全磁盘访问权限」。请改用 Chrome/Firefox 等浏览器，"
            "或从浏览器导出 cookies.txt 后用 --cookie-file。")
    domain = urllib.parse.urlparse(args.base).hostname or "linux.do"
    names = (BROWSER_AUTO_ORDER if args.from_browser == "auto"
             else [args.from_browser])
    first_error = None
    tried_map = {}
    for name in names:
        try:
            candidates, tried = collect_candidates(name, domain)
        except LdoError as e:
            if args.from_browser != "auto":
                raise
            if first_error is None:
                first_error = e
            continue
        tried_map[name] = tried
        if not candidates:
            continue
        chosen = pick_candidate(args, candidates)
        header = _cookies_header(chosen["cookies"])
        print(f"已从本机浏览器读取 cookie：{chosen['label']} / {chosen['profile']}"
              "（含 _t，未显示 cookie 值）。", file=sys.stderr)
        # 诊断：只打印实际发送的 cookie 名字（绝不打印值），一眼确认 cf_clearance 在不在
        print("发送 cookie：" + "、".join(sorted(chosen["cookies"]))
              + "（仅名字，未显示值）。", file=sys.stderr)
        if "cf_clearance" not in chosen["cookies"]:
            print("提示：这批 cookie 里没有 cf_clearance；若请求被 Cloudflare 挑战，"
                  "先在该浏览器里打开 linux.do 过一次验证、确认已登录后再重试。",
                  file=sys.stderr)
        if getattr(args, "save_cookie", False):
            save_cookie_file(header)
        return header, f"browser:{chosen['label']}/{chosen['profile']}"
    if first_error is not None and args.from_browser == "auto":
        raise first_error
    tried_labels = "、".join(BROWSER_LABELS[n] for n in names)
    lines = []
    for n in names:
        lines.append(f"{BROWSER_LABELS[n]}：")
        lines += [f"  - {t}" for t in tried_map.get(n, [])]
    raise LdoError(
        f"没有在 {tried_labels} 里找到含 _t 的 {domain} cookie（已扫描全部 profile）。\n"
        "试过的位置：\n" + "\n".join(lines) + "\n"
        "请确认已在该浏览器登录过 linux.do；若实际目录与上面对不上，"
        "把真实路径回报给开发者补进配置表。")


# ---------- HTTP ----------

class LdoError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


def looks_like_cf_challenge(status, headers, body_text):
    if status not in (403, 503):
        return False
    # 最可靠的信号：CF 在响应头里明示这是挑战页
    mitigated = (headers.get("Cf-Mitigated") or "").lower() if headers else ""
    if "challenge" in mitigated:
        return True
    low = body_text[:4000].lower()
    markers = ("just a moment", "challenge-platform", "cf-chl", "cloudflare",
               "attention required", "checking your browser")
    return any(m in low for m in markers)


def read_error_body(e):
    """尽力读 HTTPError 的响应体；连接被截断时用已读到的部分，不抛异常。"""
    import http.client
    try:
        raw = e.read()
    except http.client.IncompleteRead as ir:
        raw = ir.partial or b""
    except Exception:
        raw = b""
    try:
        if e.headers and e.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    except Exception:
        pass
    return raw.decode("utf-8", errors="replace")


IMPERSONATE_MISSING_MSG = (
    "已指定 --impersonate，但本机没有安装 curl_cffi（可选依赖）。"
    "安装命令：python3 -m pip install curl_cffi 。"
    "未安装时不会静默降级为普通请求；不加 --impersonate 则继续走标准库请求。")


def check_impersonate_available():
    """--impersonate 的前置检查：没装 curl_cffi 就明确报错，绝不静默降级。"""
    try:
        import curl_cffi  # noqa: F401
    except ImportError:
        raise LdoError(IMPERSONATE_MISSING_MSG, code=2)


def _raise_for_status(status, headers, body_text):
    """两条传输路径（urllib / curl_cffi）共用的 HTTP 错误处理。"""
    if looks_like_cf_challenge(status, headers, body_text):
        raise LdoError(
            "被 Cloudflare 挑战拦截（HTTP %d）。先看 stderr 打印的发送 cookie 名单里"
            "有没有 cf_clearance；cf_clearance 与签发时的 UA/出口 IP 绑定，可用 "
            "--user-agent 填浏览器的真实 UA；在本机与浏览器同机运行时，可加 "
            "--impersonate 对齐 TLS 指纹后复测。仍不行就改用浏览器访问。"
            "见 docs/fluxdo-notes.md。" % status, code=3)
    if status == 429:
        ra = headers.get("Retry-After", "未知") if headers else "未知"
        raise LdoError(f"被限流（HTTP 429），Retry-After: {ra}。降低频率后再试。", code=4)
    if status in (401, 403):
        raise LdoError(
            f"HTTP {status}：内容需要登录或无权访问。带上有效 cookie 再试"
            "（--cookie-file 或 LINUXDO_COOKIE）。", code=5)
    raise LdoError(f"HTTP {status}: {body_text[:300]}")


def _fetch_json_impersonated(url, headers, timeout):
    """--impersonate 路径：curl_cffi 模拟 Chrome 的 TLS 指纹发请求，
    让本机脚本客户端的指纹与用户浏览器一致，以复用用户自己的登录态。"""
    try:
        from curl_cffi import requests as cffi_requests
    except ImportError:
        raise LdoError(IMPERSONATE_MISSING_MSG, code=2)
    try:
        resp = cffi_requests.get(url, headers=headers, timeout=timeout,
                                 impersonate="chrome")
    except Exception as e:
        raise LdoError(f"curl_cffi 请求失败：{e}")
    body_text = resp.content.decode("utf-8", errors="replace") if resp.content else ""
    if 200 <= resp.status_code < 300:
        try:
            return json.loads(body_text)
        except ValueError:
            raise LdoError(f"响应不是合法 JSON：{body_text[:200]}")
    _raise_for_status(resp.status_code, resp.headers, body_text)


def fetch_json(base, path, cookie, timeout=30, extra_params=None,
               user_agent=None, impersonate=False):
    url = base.rstrip("/") + path
    if extra_params:
        url += "?" + urllib.parse.urlencode(extra_params)
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": base.rstrip("/") + "/",
        "Accept-Encoding": "gzip",
    }
    # UA 优先级：显式 --user-agent > curl_cffi 指纹自带 UA（仅 --impersonate
    # 且未指定 UA 时不发 UA 头，让指纹与 UA 保持一致）> 内置默认 UA
    ua = user_agent or (None if impersonate else USER_AGENT)
    if ua:
        headers["User-Agent"] = ua
    if cookie:
        headers["Cookie"] = cookie
        headers["Discourse-Present"] = "true"
    if impersonate:
        return _fetch_json_impersonated(url, headers, timeout)
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as e:
        _raise_for_status(e.code, e.headers, read_error_body(e))
    except urllib.error.URLError as e:
        raise LdoError(f"网络错误：{e.reason}")


def _fetch(args, path, cookie, extra_params=None):
    """按 args 里的 --user-agent / --impersonate 设置发一次请求。"""
    return fetch_json(args.base, path, cookie, args.timeout, extra_params,
                      user_agent=getattr(args, "user_agent", None),
                      impersonate=getattr(args, "impersonate", False))


# ---------- 数据裁剪 ----------

def topic_url(base, topic_id):
    return f"{base.rstrip('/')}/t/topic/{topic_id}"


def trim_topic(base, t):
    return {
        "id": t.get("id"),
        "title": t.get("title"),
        "url": topic_url(base, t.get("id")),
        "category_id": t.get("category_id"),
        "tags": t.get("tags", []),
        "posts_count": t.get("posts_count"),
        "reply_count": t.get("reply_count"),
        "views": t.get("views"),
        "like_count": t.get("like_count"),
        "created_at": t.get("created_at"),
        "last_posted_at": t.get("last_posted_at"),
        "last_poster_username": t.get("last_poster_username"),
        "pinned": t.get("pinned", False),
        "visible": t.get("visible", True),
    }


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def cooked_to_text(cooked):
    if not cooked:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", cooked)
    text = re.sub(r"</p>\s*<p>", "\n\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def trim_post(p):
    like_count = None
    for a in p.get("actions_summary") or []:
        if a.get("id") == 2:
            like_count = a.get("count")
    return {
        "id": p.get("id"),
        "post_number": p.get("post_number"),
        "username": p.get("username"),
        "created_at": p.get("created_at"),
        "reply_to_post_number": p.get("reply_to_post_number"),
        "like_count": like_count,
        "text": cooked_to_text(p.get("cooked", "")),
    }


# ---------- 命令 ----------

def cmd_latest(args, cookie):
    data = _fetch(args, "/latest.json", cookie,
                  {"page": args.page} if args.page else None)
    topics = [trim_topic(args.base, t)
              for t in data.get("topic_list", {}).get("topics", [])]
    return {"kind": "latest", "page": args.page,
            "count": len(topics[:args.limit]),
            "topics": topics[:args.limit]}


def cmd_topic(args, cookie):
    data = _fetch(args, f"/t/-/{args.id}.json", cookie)
    posts = [trim_post(p) for p in
             data.get("post_stream", {}).get("posts", [])][:args.posts]
    stream = data.get("post_stream", {}).get("stream", [])
    return {
        "kind": "topic",
        "id": data.get("id"),
        "title": data.get("title"),
        "url": topic_url(args.base, data.get("id")),
        "category_id": data.get("category_id"),
        "tags": data.get("tags", []),
        "posts_count": data.get("posts_count"),
        "views": data.get("views"),
        "created_at": data.get("created_at"),
        "posts_returned": len(posts),
        "posts_total_in_stream": len(stream),
        "posts": posts,
    }


def cmd_search(args, cookie):
    data = _fetch(args, "/search.json", cookie, {"q": args.query})
    topics_by_id = {t["id"]: t for t in data.get("topics", [])}
    results = []
    for p in data.get("posts", [])[:args.limit]:
        t = topics_by_id.get(p.get("topic_id"), {})
        results.append({
            "topic_id": p.get("topic_id"),
            "title": t.get("title"),
            "url": topic_url(args.base, p.get("topic_id")),
            "post_number": p.get("post_number"),
            "username": p.get("username"),
            "created_at": p.get("created_at"),
            "blurb": p.get("blurb", ""),
        })
    return {"kind": "search", "query": args.query,
            "count": len(results), "results": results}


def cmd_categories(args, cookie):
    data = _fetch(args, "/site.json", cookie)
    cats = []
    for c in data.get("categories", []):
        cats.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "slug": c.get("slug"),
            "parent_category_id": c.get("parent_category_id"),
            "topic_count": c.get("topic_count"),
            "post_count": c.get("post_count"),
            "description": c.get("description_text") or "",
            "read_restricted": c.get("read_restricted", False),
        })
    return {"kind": "categories", "count": len(cats), "categories": cats}


def cmd_whoami(args, cookie):
    if not cookie:
        raise LdoError("未提供 cookie，当前是匿名状态。", code=5)
    data = _fetch(args, "/session/current.json", cookie)
    u = data.get("current_user")
    if not u:
        raise LdoError("cookie 已失效：服务端没有返回 current_user。", code=5)
    return {"kind": "whoami", "user": {
        "id": u.get("id"), "username": u.get("username"),
        "name": u.get("name"), "trust_level": u.get("trust_level"),
        "admin": u.get("admin", False), "moderator": u.get("moderator", False),
    }}


# ---------- 人类可读输出 ----------

def print_human(result):
    kind = result["kind"]
    if kind == "latest":
        for t in result["topics"]:
            print(f"[{t['id']}] {t['title']}")
            print(f"    {t['url']}  回复 {t['reply_count']} 浏览 {t['views']} "
                  f"最后回复 {t['last_posted_at']} by {t['last_poster_username']}")
    elif kind == "topic":
        print(f"{result['title']}")
        print(f"{result['url']}  共 {result['posts_count']} 楼，"
              f"本次返回 {result['posts_returned']}/{result['posts_total_in_stream']}")
        for p in result["posts"]:
            print(f"\n#{p['post_number']} {p['username']} {p['created_at']}")
            print(p["text"][:500])
    elif kind == "search":
        for r in result["results"]:
            print(f"[{r['topic_id']}] {r['title']}")
            print(f"    {r['url']}  #{r['post_number']} {r['username']}: {r['blurb'][:120]}")
    elif kind == "categories":
        for c in result["categories"]:
            lock = "（需登录）" if c["read_restricted"] else ""
            print(f"[{c['id']}] {c['name']} ({c['slug']}){lock}  "
                  f"话题 {c['topic_count']} 帖子 {c['post_count']}")
    elif kind == "whoami":
        u = result["user"]
        print(f"{u['username']} (id {u['id']}) 信任等级 {u['trust_level']}")


# ---------- 入口 ----------

def build_parser():
    p = argparse.ArgumentParser(prog="ldo", description="linux.do 只读 CLI（Discourse JSON API）")
    p.add_argument("--base", default=BASE_DEFAULT, help="站点基地址，默认 https://linux.do")
    p.add_argument("--cookie-file", default=None, help="cookie 文件路径（600 权限）")
    p.add_argument("--from-browser", default=None,
                   choices=["ego", "chrome", "edge", "brave", "chromium", "arc",
                            "firefox", "safari", "auto"],
                   help="直接从本机浏览器提取 cookie（Mac 上用）：指定一个浏览器，"
                        "或 auto 按 ego→chrome→edge→brave→chromium→arc→firefox 找；"
                        "Safari 不支持")
    p.add_argument("--save-cookie", action="store_true",
                   help="配合 --from-browser：把提取到的 cookie 存回 "
                        "~/.config/linux-do/cookie.txt（600 权限）")
    p.add_argument("--user-agent", default=None,
                   help="覆盖默认 User-Agent；cf_clearance 与签发它的 UA 绑定，"
                        "被 CF 拦时填导出 cookie 的那个浏览器的真实 UA")
    p.add_argument("--impersonate", action="store_true",
                   help="请求改走 curl_cffi 模拟 Chrome 的 TLS 指纹（可选依赖，"
                        "需 python3 -m pip install curl_cffi；未装会明确报错，"
                        "不静默降级）。默认不启用，仍走标准库")
    p.add_argument("--timeout", type=int, default=30, help="请求超时秒数，默认 30")
    p.add_argument("--human", action="store_true", help="人类可读输出（默认 JSON）")
    p.add_argument("--raw", action="store_true", help="原样输出 API 返回的 JSON")
    # 子命令后面也要能跟 --human/--raw/--from-browser/--save-cookie，再挂一份到每个子命令。
    # 注意：这份必须用 default=SUPPRESS，否则子解析器的默认值会覆盖掉
    # 用户在子命令前面给出的同名参数（argparse 的经典坑）。
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--human", action="store_true", default=argparse.SUPPRESS,
                        help="人类可读输出（默认 JSON）")
    common.add_argument("--raw", action="store_true", default=argparse.SUPPRESS,
                        help="原样输出 API 返回的 JSON")
    common.add_argument("--from-browser", default=argparse.SUPPRESS,
                        choices=["ego", "chrome", "edge", "brave", "chromium", "arc",
                                 "firefox", "safari", "auto"],
                        help="直接从本机浏览器提取 cookie（同全局选项）")
    common.add_argument("--save-cookie", action="store_true",
                        default=argparse.SUPPRESS,
                        help="配合 --from-browser：把 cookie 存回默认 cookie 文件")
    common.add_argument("--user-agent", default=argparse.SUPPRESS,
                        help="覆盖默认 User-Agent（同全局选项）")
    common.add_argument("--impersonate", action="store_true",
                        default=argparse.SUPPRESS,
                        help="请求改走 curl_cffi 模拟 Chrome 指纹（同全局选项）")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("latest", parents=[common], help="最新话题列表")
    s.add_argument("--page", type=int, default=0, help="页码，默认 0")
    s.add_argument("--limit", type=int, default=30, help="最多返回条数，默认 30")
    s.set_defaults(func=cmd_latest)

    s = sub.add_parser("topic", parents=[common], help="话题详情与楼层")
    s.add_argument("id", type=int, help="话题 ID")
    s.add_argument("--posts", type=int, default=20, help="返回楼层数，默认 20")
    s.set_defaults(func=cmd_topic)

    s = sub.add_parser("search", parents=[common], help="搜索帖子")
    s.add_argument("query", help="关键词（支持 Discourse 搜索语法）")
    s.add_argument("--limit", type=int, default=20, help="最多返回条数，默认 20")
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("categories", parents=[common], help="分类列表")
    s.set_defaults(func=cmd_categories)

    s = sub.add_parser("whoami", parents=[common], help="用 cookie 验证当前登录用户")
    s.set_defaults(func=cmd_whoami)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.save_cookie and not args.from_browser:
        print("错误：--save-cookie 需要配合 --from-browser 使用。", file=sys.stderr)
        return 2
    if getattr(args, "impersonate", False):
        try:
            check_impersonate_available()
        except LdoError as e:
            print(f"错误：{e}", file=sys.stderr)
            return e.code
    try:
        cookie, source = load_cookie(args)
    except LdoError as e:
        print(f"错误：{e}", file=sys.stderr)
        return e.code
    except OSError as e:
        print(f"读取 cookie 文件失败：{e}", file=sys.stderr)
        return 1
    if args.raw:
        # --raw 需要回到各端点原始响应，这里按命令重取原始 JSON
        if args.command == "latest":
            path, params = "/latest.json", ({"page": args.page} if args.page else None)
        elif args.command == "topic":
            path, params = f"/t/-/{args.id}.json", None
        elif args.command == "search":
            path, params = "/search.json", {"q": args.query}
        elif args.command == "categories":
            path, params = "/site.json", None
        else:  # whoami
            path, params = "/session/current.json", None
        try:
            data = _fetch(args, path, cookie, params)
        except LdoError as e:
            print(f"错误：{e}", file=sys.stderr)
            return e.code
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    try:
        result = args.func(args, cookie)
    except LdoError as e:
        print(f"错误：{e}", file=sys.stderr)
        return e.code
    result["auth"] = (source if source.startswith("browser:")
                      else "cookie" if cookie else "anonymous")
    if args.human:
        print_human(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
