# -*- coding: utf-8 -*-
"""本地 SMTP 收件端，用来在没有真实邮箱的情况下验证邮件通知链路。

用法：
    python tools/smtp_sink.py --port 2525 --out logs/mail_sink
然后把 config/mail.yaml 改成：
    host: 127.0.0.1
    port: 2525
    security: none
    username: ""
    password: ""
    to: [test@local]
运行 python run.py，收到的邮件会存成 .eml 文件。
"""
from __future__ import annotations

import argparse
import socketserver
import time
from pathlib import Path


class SMTPHandler(socketserver.StreamRequestHandler):
    def reply(self, text: str) -> None:
        self.wfile.write((text + "\r\n").encode())

    def handle(self) -> None:
        out_dir: Path = self.server.out_dir  # type: ignore[attr-defined]
        self.reply("220 local-smtp-sink ready")
        mail_from = ""
        rcpt: list[str] = []
        while True:
            line = self.rfile.readline()
            if not line:
                return
            cmd = line.decode("utf-8", "replace").strip()
            upper = cmd.upper()

            if upper.startswith(("EHLO", "HELO")):
                self.wfile.write(b"250-local-smtp-sink\r\n250-8BITMIME\r\n250 OK\r\n")
            elif upper.startswith("MAIL FROM"):
                mail_from = cmd.split(":", 1)[1].strip().strip("<>")
                self.reply("250 OK")
            elif upper.startswith("RCPT TO"):
                rcpt.append(cmd.split(":", 1)[1].strip().strip("<>"))
                self.reply("250 OK")
            elif upper == "DATA":
                self.reply("354 End data with <CR><LF>.<CR><LF>")
                chunks: list[bytes] = []
                while True:
                    raw = self.rfile.readline()
                    if not raw or raw in (b".\r\n", b".\n"):
                        break
                    chunks.append(raw[1:] if raw.startswith(b"..") else raw)
                body = b"".join(chunks)
                out_dir.mkdir(parents=True, exist_ok=True)
                name = f"{time.strftime('%Y%m%d-%H%M%S')}_{len(list(out_dir.glob('*.eml')))}.eml"
                (out_dir / name).write_bytes(
                    f"X-Sink-From: {mail_from}\r\nX-Sink-To: {', '.join(rcpt)}\r\n".encode()
                    + body)
                print(f"[sink] 收到邮件 {name}（{len(body)} bytes）from={mail_from} to={rcpt}")
                rcpt = []
                self.reply("250 OK queued")
            elif upper == "QUIT":
                self.reply("221 Bye")
                return
            elif upper.startswith("RSET"):
                mail_from, rcpt = "", []
                self.reply("250 OK")
            else:
                self.reply("250 OK")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2525)
    ap.add_argument("--out", default="logs/mail_sink")
    args = ap.parse_args()

    srv = Server((args.host, args.port), SMTPHandler)
    srv.out_dir = Path(args.out)  # type: ignore[attr-defined]
    print(f"[sink] 监听 {args.host}:{args.port}，邮件存到 {srv.out_dir}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("[sink] 退出")


if __name__ == "__main__":
    main()
