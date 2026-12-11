"""搜索必须先用免 Key 的 Bing RSS，失败才降级。"""

from __future__ import annotations

import requests

from tools.builtin.search_tool import SearchTool


class _Response:
    status_code = 200
    content = """<?xml version="1.0"?>
    <rss><channel>
      <item><title>昆明天气</title><link>https://example.com/a</link>
      <description>今天晴</description></item>
    </channel></rss>""".encode()
    text = ""

    def raise_for_status(self):
        return None


def test_bing_rss_is_the_first_backend(monkeypatch):
    calls: list[str] = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Response()

    monkeypatch.setattr(requests, "get", fake_get)

    result = SearchTool().execute("昆明 天气", max_results=3)

    assert result.success is True
    assert result.data[0]["title"] == "昆明天气"
    assert calls == ["https://www.bing.com/search"]
