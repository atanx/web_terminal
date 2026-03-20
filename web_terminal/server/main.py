import asyncio
import os
from typing import Any

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .pty_session import PtySession


INDEX_HTML = """<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>web-terminal</title>
    <link rel="stylesheet" href="https://unpkg.com/xterm@latest/css/xterm.css" />
    <style>
      html, body { width: 100%; height: 100%; margin: 0; background: #000; }
      #terminal { width: 100%; height: 100%; }
    </style>
  </head>
  <body>
    <div id="terminal"></div>

    <script src="/static/xterm.js"></script>
    <script src="/static/xterm-addon-fit.js"></script>

    <script>
      const term = new Terminal({
        cursorBlink: true,
        convertEol: true,
        fontFamily: "monospace",
      });

      const fitAddon = new FitAddon.FitAddon();
      term.loadAddon(fitAddon);
      term.open(document.getElementById("terminal"));
      fitAddon.fit();

      const params = new URLSearchParams(window.location.search);
      const shell = params.get("shell") || "zsh";

      const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const wsUrl = `${wsProtocol}//${window.location.host}/ws/terminal?shell=${encodeURIComponent(shell)}`;
      const socket = new WebSocket(wsUrl);

      async function readClipboardText() {
        try {
          // 需要在“用户手势”触发（如右键/点击）下读取，某些环境仅在安全上下文可用。
          if (navigator.clipboard && window.isSecureContext) {
            return await navigator.clipboard.readText();
          }
        } catch (e) {
          // 忽略并尝试 fallback
        }

        // fallback：尽力使用 execCommand('paste') 获取剪贴板（不同内核支持程度不同）
        return await new Promise((resolve) => {
          const ta = document.createElement("textarea");
          ta.setAttribute("readonly", "readonly");
          ta.style.position = "fixed";
          ta.style.left = "-9999px";
          ta.style.top = "0";
          document.body.appendChild(ta);

          let done = false;
          const finish = (text) => {
            if (done) return;
            done = true;
            try { document.body.removeChild(ta); } catch (e) {}
            resolve(text || "");
          };

          // 尽量从 paste 事件里拿到纯文本；否则回退读 ta.value
          ta.addEventListener(
            "paste",
            (ev) => {
              try {
                const data = ev.clipboardData && ev.clipboardData.getData ? ev.clipboardData.getData("text/plain") : "";
                ev.preventDefault();
                if (data) return finish(data);
              } catch (e) {}
            },
            { once: true },
          );

          ta.focus();
          ta.select();
          try {
            document.execCommand("paste");
          } catch (e) {}

          // 不保证 paste 事件一定触发；加一个兜底超时
          setTimeout(() => finish(ta.value || ""), 60);
        });
      }

      // 右键直接粘贴：避免在 pywebview/部分内核中默认粘贴菜单不可用的问题。
      document.getElementById("terminal").addEventListener("contextmenu", async (e) => {
        e.preventDefault();
        try {
          const text = await readClipboardText();
          if (text) {
            term.focus();
            term.paste(text);
          }
        } catch (err) {
          // 不影响终端显示/选择
        }
      });

      function sendResize() {
        if (socket.readyState !== WebSocket.OPEN) return;
        socket.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
      }

      term.onData((data) => {
        if (socket.readyState !== WebSocket.OPEN) return;
        socket.send(JSON.stringify({ type: "input", data }));
      });

      socket.addEventListener("open", () => {
        sendResize();
      });

      socket.addEventListener("message", (event) => {
        let msg = null;
        try {
          msg = JSON.parse(event.data);
        } catch (e) {
          term.write(event.data);
          return;
        }

        if (msg.type === "output") {
          term.write(msg.data);
          return;
        }

        if (msg.type === "error") {
          term.writeln("\\r\\n[server] " + msg.data);
          return;
        }
      });

      socket.addEventListener("close", () => {
        term.writeln("\\r\\n[connection closed]");
      });

      window.addEventListener("resize", () => {
        try { fitAddon.fit(); } catch (e) {}
        sendResize();
      });
    </script>
  </body>
</html>
"""

app = FastAPI(title="web-terminal")

_static_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "static"))
app.mount("/static", StaticFiles(directory=_static_dir), name="static")


@app.get("/health")
async def health() -> Any:
    return {"status": "ok"}


@app.get("/")
async def index() -> HTMLResponse:
    return HTMLResponse(INDEX_HTML)


@app.websocket("/ws/terminal")
async def terminal_ws(
    websocket: WebSocket,
    shell: str = Query("zsh", description="shell: zsh|bash"),
) -> None:
    await websocket.accept()

    shell_name = shell.lower().strip()
    if shell_name not in {"zsh", "bash"}:
        shell_name = "zsh"

    session = PtySession(shell=shell_name)
    await session.start()

    output_task = asyncio.create_task(session.send_output(websocket))
    try:
        while True:
            msg_text = await websocket.receive_text()
            await session.handle_message(msg_text)
    except WebSocketDisconnect:
        pass
    finally:
        # Ensure background output task stops promptly.
        output_task.cancel()
        try:
            await output_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        await session.close()

