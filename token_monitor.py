import json
import os
import shutil
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Dict, List
from urllib import error, parse, request


APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
BUNDLED_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
CONFIG_PATH = APP_DIR / "endpoints.json"
DEFAULT_CONFIG_PATH = BUNDLED_DIR / "endpoints.json"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, dict):
        return {key: expand_env(item) for key, item in value.items()}
    if isinstance(value, list):
        return [expand_env(item) for item in value]
    return value


def read_path(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(path)
    return current


def format_metric(data: Any, spec: str) -> Any:
    if "|" not in spec:
        return read_path(data, spec)

    path, operation = spec.split("|", 1)
    value = read_path(data, path)
    if operation == "count":
        return len(value)
    if operation == "sum":
        if not isinstance(value, list):
            raise ValueError("sum 操作需要列表字段")
        return sum(item for item in value if isinstance(item, (int, float)))
    if operation.startswith("sum:"):
        item_path = operation.split(":", 1)[1]
        if not isinstance(value, list):
            raise ValueError("sum:<path> 操作需要列表字段")
        total = 0
        for item in value:
            item_value = read_path(item, item_path)
            if isinstance(item_value, (int, float)):
                total += item_value
        return total
    raise ValueError(f"未知聚合操作: {operation}")


@dataclass
class EndpointConfig:
    name: str
    url: str
    method: str = "GET"
    headers: Dict[str, str] = field(default_factory=dict)
    query: Dict[str, str] = field(default_factory=dict)
    body: Any = None
    refresh_seconds: int = 60
    metrics: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "EndpointConfig":
        return cls(
            name=raw["name"],
            url=raw["url"],
            method=raw.get("method", "GET").upper(),
            headers=raw.get("headers", {}),
            query=raw.get("query", {}),
            body=raw.get("body"),
            refresh_seconds=int(raw.get("refresh_seconds", 60)),
            metrics=raw.get("metrics", {}),
        )


class EndpointPoller:
    def __init__(self, config: EndpointConfig):
        self.config = config

    def fetch(self) -> Dict[str, Any]:
        url = expand_env(self.config.url)
        query = expand_env(self.config.query)
        if query:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{parse.urlencode(query)}"

        headers = expand_env(self.config.headers)
        body = None
        if self.config.body is not None:
            body = json.dumps(expand_env(self.config.body)).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")

        req = request.Request(url, method=self.config.method, headers=headers, data=body)
        with request.urlopen(req, timeout=30) as response:
            payload = response.read().decode("utf-8")
            data = json.loads(payload)

        metrics: Dict[str, Any] = {}
        for label, json_path in self.config.metrics.items():
            try:
                metrics[label] = format_metric(data, json_path)
            except Exception as exc:
                metrics[label] = f"字段错误: {exc}"

        return metrics


class MonitorApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("通用 API Token 监测器")
        self.geometry("980x620")
        self.minsize(860, 520)

        self.configs: List[EndpointConfig] = []
        self.pollers: Dict[str, EndpointPoller] = {}
        self.running = False
        self.stop_event = threading.Event()
        self.threads: List[threading.Thread] = []

        self._build_ui()
        self.load_config()

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        toolbar = ttk.Frame(container)
        toolbar.pack(fill=tk.X)

        ttk.Button(toolbar, text="重新加载配置", command=self.load_config).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="立即刷新", command=self.refresh_once).pack(side=tk.LEFT, padx=8)
        self.toggle_button = ttk.Button(toolbar, text="开始实时监测", command=self.toggle_monitoring)
        self.toggle_button.pack(side=tk.LEFT)
        ttk.Button(toolbar, text="打开配置编辑器", command=self.open_config_editor).pack(side=tk.LEFT, padx=8)

        self.status_var = tk.StringVar(value="未开始")
        ttk.Label(toolbar, textvariable=self.status_var).pack(side=tk.RIGHT)

        columns = ("endpoint", "metric", "value", "updated", "status")
        self.tree = ttk.Treeview(container, columns=columns, show="headings", height=16)
        self.tree.heading("endpoint", text="API / 端点")
        self.tree.heading("metric", text="指标")
        self.tree.heading("value", text="数值")
        self.tree.heading("updated", text="更新时间")
        self.tree.heading("status", text="状态")
        self.tree.column("endpoint", width=210)
        self.tree.column("metric", width=180)
        self.tree.column("value", width=180)
        self.tree.column("updated", width=180)
        self.tree.column("status", width=180)
        self.tree.pack(fill=tk.BOTH, expand=True, pady=12)

        log_frame = ttk.LabelFrame(container, text="日志")
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(log_frame, height=8, wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def load_config(self) -> None:
        if not CONFIG_PATH.exists() and DEFAULT_CONFIG_PATH.exists():
            shutil.copy2(DEFAULT_CONFIG_PATH, CONFIG_PATH)

        if not CONFIG_PATH.exists():
            messagebox.showwarning("缺少配置", f"找不到配置文件: {CONFIG_PATH}")
            return

        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            self.configs = [EndpointConfig.from_dict(item) for item in raw.get("endpoints", [])]
            self.pollers = {item.name: EndpointPoller(item) for item in self.configs}
            self._reset_rows()
            self.log(f"已加载 {len(self.configs)} 个端点配置")
        except Exception as exc:
            messagebox.showerror("配置错误", str(exc))

    def _reset_rows(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for config in self.configs:
            if not config.metrics:
                self.tree.insert("", tk.END, iid=f"{config.name}:状态", values=(config.name, "状态", "-", "-", "未配置指标"))
            for metric in config.metrics:
                row_id = f"{config.name}:{metric}"
                self.tree.insert("", tk.END, iid=row_id, values=(config.name, metric, "-", "-", "等待刷新"))

    def refresh_once(self) -> None:
        threading.Thread(target=self._refresh_all, daemon=True).start()

    def _refresh_all(self) -> None:
        for config in self.configs:
            self._refresh_endpoint(config)

    def _refresh_endpoint(self, config: EndpointConfig) -> None:
        try:
            metrics = self.pollers[config.name].fetch()
            updated = now_text()
            for metric, value in metrics.items():
                self._update_row(config.name, metric, value, updated, "正常")
            self.log(f"{config.name} 刷新成功")
        except error.HTTPError as exc:
            detail = f"HTTP {exc.code}: {exc.reason}"
            self._mark_endpoint(config.name, detail)
            self.log(f"{config.name} 刷新失败: {detail}")
        except Exception as exc:
            self._mark_endpoint(config.name, str(exc))
            self.log(f"{config.name} 刷新失败: {exc}")

    def _update_row(self, endpoint: str, metric: str, value: Any, updated: str, status: str) -> None:
        row_id = f"{endpoint}:{metric}"
        values = (endpoint, metric, str(value), updated, status)
        self.after(0, lambda: self.tree.set(row_id, column="value", value=values[2]) if self.tree.exists(row_id) else None)
        self.after(0, lambda: self.tree.item(row_id, values=values) if self.tree.exists(row_id) else None)

    def _mark_endpoint(self, endpoint: str, status: str) -> None:
        updated = now_text()
        for row_id in self.tree.get_children():
            values = self.tree.item(row_id, "values")
            if values and values[0] == endpoint:
                self.after(0, lambda item=row_id: self.tree.item(item, values=(endpoint, self.tree.item(item, "values")[1], "-", updated, status)))

    def toggle_monitoring(self) -> None:
        if self.running:
            self.stop_event.set()
            self.running = False
            self.toggle_button.configure(text="开始实时监测")
            self.status_var.set("已停止")
            self.log("已停止实时监测")
            return

        self.stop_event.clear()
        self.running = True
        self.toggle_button.configure(text="停止实时监测")
        self.status_var.set("实时监测中")
        self.log("已开始实时监测")

        self.threads = []
        for config in self.configs:
            thread = threading.Thread(target=self._poll_loop, args=(config,), daemon=True)
            thread.start()
            self.threads.append(thread)

    def _poll_loop(self, config: EndpointConfig) -> None:
        while not self.stop_event.is_set():
            self._refresh_endpoint(config)
            self.stop_event.wait(max(5, config.refresh_seconds))

    def open_config_editor(self) -> None:
        editor = tk.Toplevel(self)
        editor.title("endpoints.json")
        editor.geometry("860x560")

        text = tk.Text(editor, wrap=tk.NONE)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert("1.0", CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else "{\n  \"endpoints\": []\n}\n")

        button_bar = ttk.Frame(editor, padding=(10, 0, 10, 10))
        button_bar.pack(fill=tk.X)

        def save() -> None:
            try:
                content = text.get("1.0", tk.END).strip() + "\n"
                json.loads(content)
                CONFIG_PATH.write_text(content, encoding="utf-8")
                self.load_config()
                editor.destroy()
            except Exception as exc:
                messagebox.showerror("保存失败", str(exc))

        ttk.Button(button_bar, text="保存并重新加载", command=save).pack(side=tk.RIGHT)

    def log(self, message: str) -> None:
        def append() -> None:
            self.log_text.insert(tk.END, f"[{now_text()}] {message}\n")
            self.log_text.see(tk.END)

        self.after(0, append)

    def destroy(self) -> None:
        self.stop_event.set()
        super().destroy()


if __name__ == "__main__":
    app = MonitorApp()
    app.mainloop()
