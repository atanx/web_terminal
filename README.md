
# web_terminal

一个用于web_terminal的工具，可以读取web_terminal的日志文件，并按照时间顺序执行web_terminal请求。

## Features


## 安装

```bash
# 本地
pip install web_terminal -i https://pypi.org/simple/
# 阿里云
pip install web_terminal -i https://pypi.org/simple/
```

## 用法

```bash
python -m web_terminal <log_file>
```


## 启动 Web 版 Terminal

项目现在支持用 `xterm.js` + `WebSocket` + `FastAPI` + `pty` 直接跑一个浏览器终端。

```bash
pip install -e .
uvicorn web_terminal.server.main:app --reload --host 0.0.0.0 --port 8000
```

打开：`http://localhost:8000/?shell=zsh` 或 `http://localhost:8000/?shell=bash`


## 启动 Desktop 套壳（pywebview）

```bash
pip install -e ".[desktop]"
python -m web_terminal.desktop --shell zsh
```

### 开发配置

```bash
# 克隆仓库
git clone git@github.com:atanx/web_terminal.git
cd web_terminal

# 安装开发依赖
pip install -e ".[dev]"

# 手动修改修改__init__.py中的__version__， 然后打包
make build

# 上传到xmov-pypi, 需要安装twine， 配置~/.pypirc
make upload
```

    