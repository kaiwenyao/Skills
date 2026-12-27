#!/usr/bin/env python3
"""决定服务该监听哪些地址：局域网和 tailnet 能访问，公网不能访问。只用标准库。

  detect                     判断本机网络，列出该监听的地址
  ports 3000:80 [...]        给 docker run 用的 -p 参数
  compose -o FILE [-- ARGS]  生成覆盖端口的 compose 文件，ARGS 是 docker compose 的全局参数
  forward PORT [...]         把 127.0.0.1:PORT 转发到其他允许的地址（非 Docker、机器有公网时用）
  check PORT [...]           实际连接每个本机地址，确认该通的通、公网不通
"""
import argparse
import asyncio
import ipaddress
import json
import os
import platform
import re
import shlex
import socket
import subprocess
import sys
import urllib.error
import urllib.request

LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
CGNAT = ipaddress.ip_network("100.64.0.0/10")
VIRTUAL = re.compile(r"^(docker|br-|veth|virbr|cni|flannel|cali|podman|lxc|lxd|incus|bridge|vmnet|vboxnet)")
OVERLAY = re.compile(r"^(tailscale|wg|zt|feth|nebula)")
TUNNEL = re.compile(r"^(utun|tun|tap|ppp|gif|ipsec|Meta|clash|sing)", re.I)
CLOUD = re.compile(
    r"amazon|ec2|google|alibaba|tencent|digitalocean|hetzner|vultr|linode|akamai|oraclecloud|"
    r"openstack|huawei ?cloud|volcengine|bytedance|ucloud|scaleway|upcloud|7783-7084-3265-9085-8269-3286-77", re.I)
# 数据库、缓存、消息队列：多半是弱密码或没有密码，默认只给本机
PRIVATE_PORTS = {1433, 1521, 2375, 2379, 3306, 5432, 5672, 6379, 6380, 7687, 8123, 9042, 9092,
                 9200, 9300, 11211, 26257, 27017, 27018, 33060}
COMPOSE_NAMES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")


def sh(*cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def die(msg):
    sys.exit("错误：" + msg)


def interfaces():
    """[(网卡, 地址)]，含 IPv4 和 IPv6。"""
    out = sh("ip", "-j", "addr") if platform.system() == "Linux" else ""
    if out:
        return [(i["ifname"], a["local"]) for i in json.loads(out)
                for a in i.get("addr_info", []) if a.get("local")]
    found, name = [], None
    for line in (sh("ifconfig") or sh("/sbin/ifconfig")).splitlines():
        if m := re.match(r"^([^\s:]+)", line):
            name = m[1]
        elif m := re.match(r"\s+inet6? (?:addr:)?\s*([0-9a-fA-F.:]+)", line):
            found.append((name, m[1]))
    if not found:
        die("读不到网卡信息（需要 ip 或 ifconfig 命令）")
    return found


def classify(name, addr, tailnet):
    ip = ipaddress.ip_address(addr)
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "ignore"
    if ip.version == 6:
        return "public6" if ip.is_global else "ignore"
    if addr in tailnet or (ip in CGNAT and re.match(r"^(tailscale|utun)", name)):
        return "tailnet"
    if VIRTUAL.match(name):
        return "container"
    if any(ip in n for n in LAN):
        if OVERLAY.match(name):
            return "vlan"
        return "tunnel" if TUNNEL.match(name) else "lan"
    return "public"  # 含运营商 CGNAT：同一运营商的陌生人可能访问得到，按公网处理


def cloud_vendor():
    """云主机常见的情况：网卡上只有内网 IP，但公网 IP 一对一映射过来。"""
    if platform.system() != "Linux":
        return ""
    for f in ("sys_vendor", "product_name", "board_vendor", "chassis_asset_tag", "bios_vendor"):
        try:
            with open("/sys/class/dmi/id/" + f) as fh:
                text = fh.read().strip()
        except OSError:
            continue
        if CLOUD.search(text):
            return text
    # 必须收到 HTTP 回应才算：透明代理会让任何连接看起来都成功
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://169.254.169.254/latest/meta-data/", timeout=1) as r:
            return "metadata service" if r.status == 200 else ""
    except urllib.error.HTTPError as e:
        return "metadata service" if e.code == 401 else ""
    except (OSError, ValueError):
        return ""


def detect(mode="auto"):
    tailnet = set(sh("tailscale", "ip", "-4").split())
    addrs = [{"iface": n, "addr": a, "kind": classify(n, a, tailnet)} for n, a in interfaces()]
    public = [a for a in addrs if a["kind"] == "public"]
    vendor = cloud_vendor() if mode in ("auto", "cloud") else ""
    if mode == "auto":
        mode = "public" if public else "cloud" if vendor else "private"
    reach = [a["addr"] for a in addrs if a["kind"] in ("tailnet", "vlan")]
    skipped = []
    for a in addrs:
        if a["kind"] != "lan":
            continue
        # 云主机上，内网 IP 可能就是公网 IP 映射到的地址，监听它等于暴露
        mapped = mode == "cloud" or (vendor and a["iface"] in {p["iface"] for p in public})
        (skipped if mapped else reach).append(a["addr"])
    reach = list(dict.fromkeys(reach))
    return {
        "mode": mode, "cloud": vendor, "addresses": addrs,
        "bind": ["0.0.0.0"] if mode == "private" else ["127.0.0.1"] + reach,
        "allowed": ["127.0.0.1"] + reach, "skipped_lan": skipped,
        "public": [a["addr"] for a in public],
    }


def cmd_detect(a):
    net = detect(a.mode)
    if a.json:
        print(json.dumps(net, ensure_ascii=False, indent=2))
        return
    print({"private": "网络：本机没有公网 IP，监听 0.0.0.0（只用 IPv4）",
           "public": "网络：网卡上有公网 IP，只监听下面列出的地址，不要用 0.0.0.0",
           "cloud": f"网络：云主机（{net['cloud'] or '手动指定'}），公网 IP 可能映射到内网 IP，"
                    "不要用 0.0.0.0，也不监听内网 IP"}[net["mode"]])
    print("监听：" + " ".join(net["bind"]))
    print("访问：" + " ".join(net["allowed"]))
    if net["public"]:
        print("不监听的公网地址：" + " ".join(net["public"]))
    if net["skipped_lan"]:
        print("不监听的内网地址：" + " ".join(net["skipped_lan"]))
    if net["bind"] == ["127.0.0.1"]:
        print("只剩 localhost 可用：没有 tailnet 或安全的局域网地址，远程访问要用 SSH 端口转发")


def port_free(addr, port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((addr, port))
        except PermissionError:
            return True  # 低端口没权限试，交给 Docker
        except OSError:
            return False
    # macOS 上 0.0.0.0 和 127.0.0.1 可以同时被占用，再连一次确认
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1" if addr == "0.0.0.0" else addr, port)) != 0


def cmd_ports(a):
    flags = []
    net = detect(a.mode)
    for spec in a.spec:
        m = re.fullmatch(r"(\d+)(?::(\d+))?(/udp|/tcp)?", spec)
        if not m:
            die(f"端口写法是 主机端口:容器端口，收到 {spec}")
        if m[3] != "/udp" and not all(port_free(ip, int(m[1])) for ip in net["bind"]):
            print(f"注意：端口 {m[1]} 已被占用", file=sys.stderr)
        flags += [f"-p {ip}:{m[1]}:{m[2] or m[1]}{m[3] or ''}" for ip in net["bind"]]
    print(" ".join(flags))


def cmd_compose(a):
    args = a.args[1:] if a.args[:1] == ["--"] else a.args
    if not any(x in ("-f", "--file") or x.startswith(("-f=", "--file=")) for x in args):
        if os.environ.get("COMPOSE_FILE") or "COMPOSE_FILE=" in _read(".env"):
            die("项目用 COMPOSE_FILE 指定了文件，请在 -- 后面用 -f 逐个写出来")
        base = next((n for n in COMPOSE_NAMES if os.path.exists(n)), None)
        if not base:
            die("当前目录没有 compose 文件，请在 -- 后面用 -f 指定")
        # 一旦使用 -f，compose 不再自动读取 override 文件，要自己带上
        stem = base.rsplit(".", 1)[0]
        extra = next((f"{stem}.override.{e}" for e in ("yaml", "yml")
                      if os.path.exists(f"{stem}.override.{e}")), None)
        args = ["-f", base] + (["-f", extra] if extra else []) + args
    r = subprocess.run(["docker", "compose", *args, "config", "--format", "json"],
                       capture_output=True, text=True)
    if r.returncode:
        die("docker compose config 失败：\n" + r.stderr.strip())
    cfg = json.loads(r.stdout)
    services = cfg.get("services", {})
    net = detect(a.mode)
    remap = {}
    for m in a.map:
        if not re.fullmatch(r"\d+=\d+", m):
            die(f"--map 的写法是 原端口=新端口，收到 {m}")
        old, new = m.split("=")
        remap[old] = new
    images = [s.get("image") for s in services.values()]
    out, warn, rows = [], [], []
    for name, svc in services.items():
        lines, ports, seen = [], [], set()
        for p in svc.get("ports") or []:
            target, proto = int(p["target"]), p.get("protocol", "tcp")
            published = str(p.get("published") or target).split("-")[0]
            published = remap.get(published, published)
            if (published, target, proto) in seen:
                continue  # 原文件给同一端口写了多个地址
            seen.add((published, target, proto))
            local = target in PRIVATE_PORTS or name in a.local_only
            local = local and name not in a.share
            ips = ["127.0.0.1"] if local else net["bind"]
            if proto == "tcp" and not all(port_free(ip, int(published)) for ip in ips):
                warn.append(f"端口 {published}（{name}）已被占用；若不是本项目上次启动的容器，用 --map {published}=新端口")
            ports += [f"{ip}:{published}:{target}/{proto}" for ip in ips]
            rows.append(f"  {name}: {published} -> {target}/{proto}  {'仅本机' if local else '本机 + 局域网/tailnet'}")
        if ports:
            lines.append("    ports: !override")
            lines += [f"      - {json.dumps(p)}" for p in ports]
        if svc.get("network_mode") == "host":
            warn.append(f"{name} 使用 host 网络，端口覆盖对它无效，要另外确认它监听的地址")
        if a.isolate:
            if svc.get("container_name"):
                lines.append("    container_name: !reset null")
            if svc.get("build") and svc.get("image") and images.count(svc["image"]) == 1:
                lines.append("    image: !reset null")
        if lines:
            out += [f"  {json.dumps(name)}:"] + lines
    if a.isolate:
        prefix = cfg.get("name", "") + "_"
        for kind in ("volumes", "networks"):
            for key, v in (cfg.get(kind) or {}).items():
                if v and (v.get("external") or not v.get("name", prefix).startswith(prefix)):
                    warn.append(f"{kind} 里的 {key} 用了固定名字，会和其他环境共用")
    path = os.path.abspath(a.output)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("# 由 netbind.py 生成，不要提交\n" + ("services:\n" + "\n".join(out) if out else "services: {}") + "\n")
    print("端口：\n" + ("\n".join(rows) or "  没有服务对外发布端口"))
    for w in warn:
        print("注意：" + w)
    print("之后所有命令都在当前目录用这个前缀：")
    print("  " + shlex.join(["docker", "compose", *args, "-f", path]))


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


async def _forward(ports, addrs):
    async def pipe(r, w):
        try:
            while data := await r.read(65536):
                w.write(data)
                await w.drain()
            if w.can_write_eof():
                w.write_eof()
        except OSError:
            w.close()

    def handler(port):
        async def handle(r, w):
            try:
                r2, w2 = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                w.close()
                return
            await asyncio.gather(pipe(r, w2), pipe(r2, w))
            w.close()
            w2.close()
        return handle

    servers = [await asyncio.start_server(handler(p), ip, p) for p in ports for ip in addrs]
    print("转发中：" + " ".join(f"{ip}:{p}" for p in ports for ip in addrs), flush=True)
    await asyncio.gather(*(s.serve_forever() for s in servers))


def cmd_forward(a):
    net = detect(a.mode)
    if net["mode"] == "private":
        die("本机没有公网 IP，直接让服务监听 0.0.0.0 就行，不需要转发")
    addrs = [x for x in net["allowed"] if x != "127.0.0.1"]
    if not addrs:
        die("除了 localhost 没有可以安全监听的地址")
    try:
        asyncio.run(_forward(a.port, addrs))
    except KeyboardInterrupt:
        pass
    except OSError as e:
        die(str(e))


def cmd_check(a):
    net, bad = detect(a.mode), False
    local_only = set(a.local_only)
    for port in a.port + a.local_only:
        for item in net["addresses"]:
            addr, kind = item["addr"], item["kind"]
            if kind in ("ignore", "container", "tunnel") or addr == "::1":
                continue
            want = addr in net["allowed"] and (port not in local_only or kind == "loopback")
            fam = socket.AF_INET6 if ":" in addr else socket.AF_INET
            with socket.socket(fam) as s:
                s.settimeout(2)
                got = s.connect_ex((addr, port)) == 0
            if kind == "loopback" and addr != "127.0.0.1":
                continue
            state = "正常" if got == want else "不该能访问，立即停掉" if got else "访问不到"
            bad |= got != want
            host = f"[{addr}]" if ":" in addr else addr
            print(f"{state}  {host}:{port}  {kind}  {'通' if got else '不通'}")
    sys.exit(1 if bad else 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn):
        s = sub.add_parser(name)
        s.add_argument("--mode", choices=("auto", "private", "public", "cloud"), default="auto",
                       help="自动判断不对时手动指定")
        s.set_defaults(fn=fn)
        return s

    add("detect", cmd_detect).add_argument("--json", action="store_true")
    add("ports", cmd_ports).add_argument("spec", nargs="+")
    s = add("compose", cmd_compose)
    s.add_argument("-o", "--output", required=True)
    s.add_argument("--isolate", action="store_true", help="去掉固定的容器名和镜像名，避免和本地环境冲突")
    s.add_argument("--map", action="append", default=[], metavar="原端口=新端口")
    s.add_argument("--local-only", action="append", default=[], metavar="服务名")
    s.add_argument("--share", action="append", default=[], metavar="服务名", help="数据库等也开放给局域网")
    s.add_argument("args", nargs=argparse.REMAINDER)
    add("forward", cmd_forward).add_argument("port", nargs="+", type=int)
    s = add("check", cmd_check)
    s.add_argument("port", nargs="*", type=int)
    s.add_argument("--local-only", nargs="+", default=[], type=int, metavar="PORT")
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
