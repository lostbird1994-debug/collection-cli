"""朝花夕拾 CLI 的离线单元测试：不连接真实后端，也不改动正式资料库。

运行：python3 -m unittest discover -s cli -p 'test_*.py' -v
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location("zhs", Path(__file__).with_name("zhs.py"))
zhs = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(zhs)


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, object]] = []
        self.responses: list[object] = []
        self.entries_data = [
            {"id": "sync-abc123", "title": "A", "author": "甲", "manual_tags": ["读书"], "collected_at": "2026-01-01T00:00:00"},
            {"id": "sync-abc124", "title": "B", "author": "乙", "manual_tags": [], "collected_at": "2026-01-02T00:00:00"},
            {"id": "entry-xyz", "title": "C", "author": "丙", "manual_tags": [], "is_deleted": True},
        ]

    def _respond(self):
        return self.responses.pop(0) if self.responses else {}

    def get(self, path, **params):
        self.calls.append(("GET", path, params))
        return self._respond()

    def post(self, path, payload=None, **kwargs):
        self.calls.append(("POST", path, payload))
        return self._respond()

    def post_multipart(self, path, fields, files, timeout=300.0):
        self.calls.append(("POST-MULTIPART", path, {"fields": fields, "files": files}))
        return self._respond()

    def patch(self, path, payload):
        self.calls.append(("PATCH", path, payload))
        return self._respond()

    def request(self, method, path, **kwargs):
        self.calls.append((method.upper(), path, kwargs))
        return self._respond()

    def entries(self, include_deleted=False):
        if include_deleted:
            return list(self.entries_data)
        return [item for item in self.entries_data if not item.get("is_deleted")]

    def resolve_entry(self, value):
        ids = [item["id"] for item in self.entries_data]
        if value in ids:
            return value
        matches = [item for item in ids if item.startswith(value)]
        if len(matches) == 1:
            return matches[0]
        raise RuntimeError(f"未找到收藏：{value}")


def parse(argv):
    parser = zhs.build_parser()
    return parser.parse_args(argv)


class PureHelpersTest(unittest.TestCase):
    def test_infer_provider(self):
        self.assertEqual(zhs.infer_provider("https://www.xiaohongshu.com/explore/abc"), "xhs")
        self.assertEqual(zhs.infer_provider("http://xhslink.com/a/xyz"), "xhs")
        self.assertEqual(zhs.infer_provider("https://www.bilibili.com/video/BV1xx"), "bilibili")
        self.assertEqual(zhs.infer_provider("https://b23.tv/abc"), "bilibili")
        self.assertEqual(zhs.infer_provider("https://mp.weixin.qq.com/s/abc"), "wechat")
        self.assertEqual(zhs.infer_provider("https://v.douyin.com/abc"), "douyin")
        self.assertIsNone(zhs.infer_provider("https://example.com/page"))
        # 不能被相似后缀骗到
        self.assertIsNone(zhs.infer_provider("https://notxiaohongshu.com/a"))

    def test_extract_urls_from_share_text(self):
        text = "复制这条消息打开小红书，看看【标题】 https://www.xiaohongshu.com/explore/abc123?x=1，超好看！"
        urls = zhs.extract_urls(text)
        self.assertEqual(urls, ["https://www.xiaohongshu.com/explore/abc123?x=1"])
        multi = zhs.extract_urls("先看主页 https://www.xiaohongshu.com/user/profile/1 再看 https://www.xiaohongshu.com/explore/2。")
        self.assertEqual(len(multi), 2)

    def test_truncate_respects_cjk_width(self):
        self.assertEqual(zhs.dwidth("中文ab"), 6)
        cut = zhs.truncate("中文中文中文", 5)
        self.assertLessEqual(zhs.dwidth(cut), 5)
        self.assertTrue(cut.endswith("…"))
        self.assertEqual(zhs.truncate("短", 9), "短")

    def test_render_table(self):
        table = zhs.render_table(["ID", "标题"], [["a", "中文标题"]])
        self.assertIn("标题", table)
        self.assertIn("中文标题", table)
        self.assertEqual(zhs.render_table(["ID"], []), "（没有结果）")


class ResolveEntryTest(unittest.TestCase):
    def test_prefix_resolution(self):
        client = FakeClient()
        # 唯一前缀可以解析
        self.assertEqual(zhs.Client.resolve_entry(client, "entry-x"), "entry-xyz")
        # 多个匹配要报错提醒写长一点
        with self.assertRaises(RuntimeError):
            zhs.Client.resolve_entry(client, "sync-abc12")
        # 不存在
        with self.assertRaises(RuntimeError):
            zhs.Client.resolve_entry(client, "nope")


class WriteCommandTest(unittest.TestCase):
    def test_add_extracts_url_and_posts_import(self):
        client = FakeClient()
        client.responses.append({"id": "job-1", "stage": "processing", "provider": "xhs", "title": "帖子"})
        args = parse(["add", "分享文案 https://www.xiaohongshu.com/explore/abc 复制打开"])
        with mock.patch("builtins.print"):
            code = zhs.cmd_add(client, args)
        self.assertEqual(code, 0)
        method, path, payload = client.calls[0]
        self.assertEqual((method, path), ("POST", "/api/imports"))
        self.assertEqual(payload["url"], "https://www.xiaohongshu.com/explore/abc")
        self.assertEqual(payload["provider"], "xhs")
        self.assertEqual(payload["source"], "CLI")

    def test_add_unknown_provider_rejected(self):
        client = FakeClient()
        args = parse(["add", "https://example.com/x"])
        with self.assertRaises(RuntimeError):
            zhs.cmd_add(client, args)
        self.assertEqual(client.calls, [])

    def test_tag_add_payload(self):
        client = FakeClient()
        client.responses.append({"status": "applied", "action": {"id": "act-1"}, "affected_items": []})
        args = parse(["tag", "add", "sync-abc123,sync-abc124", "读书", "旅行"])
        with mock.patch("builtins.print"):
            zhs.cmd_tag(client, args)
        method, path, payload = client.calls[0]
        self.assertEqual((method, path), ("POST", "/api/agent/entries/actions"))
        self.assertEqual(payload["operation"], "add_tags")
        self.assertEqual(payload["entry_ids"], ["sync-abc123", "sync-abc124"])
        self.assertEqual(payload["tags"], ["读书", "旅行"])
        self.assertTrue(payload["idempotency_key"])

    def test_delete_requires_confirmation_then_sends_confirm(self):
        client = FakeClient()
        client.responses.append({"status": "confirmation_required", "affected_items": [{"entry_id": "sync-abc123", "title": "A"}]})
        args = parse(["delete", "sync-abc123"])
        with self.assertRaises(zhs.ConfirmationRequired):
            zhs.cmd_delete(client, args)
        self.assertEqual(zhs.Client.resolve_entry(client, "sync-abc123"), "sync-abc123")
        # 首次调用没有带 confirm
        self.assertNotIn("confirm", client.calls[0][2])

        client2 = FakeClient()
        client2.responses.append({"status": "applied", "action": {"id": "act-2"}, "affected_items": []})
        args_yes = parse(["delete", "sync-abc123", "-y"])
        with mock.patch("builtins.print"):
            zhs.cmd_delete(client2, args_yes)
        payload = client2.calls[0][2]
        self.assertEqual(payload["operation"], "permanent_delete")
        self.assertTrue(payload["confirm"])

    def test_trash_and_restore(self):
        client = FakeClient()
        client.responses.append({"status": "applied", "action": {"id": "a1"}, "affected_items": []})
        args = parse(["trash", "sync-abc123"])
        with mock.patch("builtins.print"):
            zhs.cmd_trash(client, args)
        self.assertEqual(client.calls[0][2]["operation"], "trash")

    def test_memo_add_payload(self):
        client = FakeClient()
        client.responses.append({"id": "memo-1", "title": "想法"})
        args = parse(["memo", "add", "正文 **重点**", "--title", "想法", "--tag", "复盘", "--ref", "sync-abc123"])
        with mock.patch("builtins.print"):
            zhs.cmd_memo_add(client, args)
        method, path, payload = client.calls[0]
        self.assertEqual((method, path), ("POST", "/api/agent/memos"))
        self.assertEqual(payload["title"], "想法")
        self.assertEqual(payload["content"], "正文 **重点**")
        self.assertEqual(payload["tags"], ["复盘"])
        self.assertEqual(payload["references"], [{"entry_id": "sync-abc123", "position": "append"}])

    def test_memo_edit_requires_change(self):
        client = FakeClient()
        args = parse(["memo", "edit", "memo-1"])
        with self.assertRaises(RuntimeError):
            zhs.cmd_memo_edit(client, args)
        self.assertEqual(client.calls, [])

    def test_list_filter_by_tag_and_limit(self):
        client = FakeClient()
        client.responses.append(None)  # placeholder not used by entries()
        args = parse(["list", "--tag", "读书", "--limit", "5"])
        printed: list[str] = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
            zhs.cmd_list(client, args)
        output = "\n".join(printed)
        self.assertIn("sync-abc123", output)
        self.assertNotIn("sync-abc124", output)

    def test_json_flag_passthrough(self):
        client = FakeClient()
        client.responses.append({"status": "applied", "action": {"id": "a"}, "affected_items": []})
        args = parse(["trash", "--json", "sync-abc123"])
        printed: list[str] = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
            zhs.cmd_trash(client, args)
        parsed = json.loads("\n".join(printed))
        self.assertEqual(parsed["status"], "applied")

    def test_api_passthrough(self):
        client = FakeClient()
        client.responses.append({"ok": True})
        args = parse(["api", "POST", "/api/example", "--data", '{"a": 1}'])
        printed: list[str] = []
        with mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
            zhs.cmd_api(client, args)
        method, path, kwargs = client.calls[0]
        self.assertEqual((method, path), ("POST", "/api/example"))
        self.assertEqual(kwargs["data"], {"a": 1})
        self.assertEqual(json.loads("\n".join(printed)), {"ok": True})


class PostCommandTest(unittest.TestCase):
    def _make_files(self, tmp: Path) -> tuple[Path, Path]:
        image = tmp / "一.jpg"
        image.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
        clip = tmp / "二.png"
        clip.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return image, clip

    def test_encode_multipart_fields_files_and_mime(self):
        tmp = Path(tempfile.mkdtemp())
        image = tmp / "a.jpg"
        image.write_bytes(b"jpgbytes")
        body, content_type = zhs.encode_multipart([("title", "标题")], [("files", image)])
        self.assertTrue(content_type.startswith("multipart/form-data; boundary="))
        boundary = content_type.split("boundary=", 1)[1]
        self.assertIn(b'name="title"', body)
        self.assertIn("标题".encode("utf-8"), body)
        self.assertIn(b'name="files"; filename="a.jpg"', body)
        self.assertIn(b"Content-Type: image/jpeg", body)
        self.assertIn(b"jpgbytes", body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode("ascii")))

    def test_post_creates_post_with_files_and_tags(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            image, clip = self._make_files(Path(tmp_name))
            client = FakeClient()
            created = {"id": "entry-1", "title": "周末", "manual_tags": [], "preview_media": [{"id": "m1"}, {"id": "m2"}]}
            detail = {**created, "manual_tags": ["旅行", "读书"]}
            client.responses.extend([created, {}, detail])
            args = parse(["post", str(image), str(clip), "--title", "周末", "--content", "随手记", "--tag", "旅行", "--tag", "读书"])
            printed: list[str] = []
            with mock.patch("builtins.print", side_effect=lambda *a, **k: printed.append(" ".join(str(x) for x in a))):
                code = zhs.cmd_post(client, args)
            self.assertEqual(code, 0)
            method, path, payload = client.calls[0]
            self.assertEqual((method, path), ("POST-MULTIPART", "/api/entries/manual"))
            self.assertEqual(payload["files"], [("files", image), ("files", clip)])
            fields = payload["fields"]
            self.assertEqual(fields["title"], "周末")
            self.assertEqual(fields["content"], "随手记")
            self.assertEqual(fields["manual_kind"], "post")
            self.assertEqual(fields["content_format"], "plain")
            self.assertEqual(fields["paper_style"], "ruled")
            self.assertEqual(client.calls[1], ("PATCH", "/api/entries/entry-1/tags", {"manual_tags": ["旅行", "读书"]}))
            self.assertEqual(client.calls[2][0:2], ("GET", "/api/entries/entry-1"))
            self.assertIn("entry-1", "\n".join(printed))

    def test_post_requires_explicit_title(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as tmp_name:
            image, _ = self._make_files(Path(tmp_name))
            args = parse(["post", str(image)])
            with self.assertRaises(RuntimeError):
                zhs.cmd_post(client, args)
        self.assertEqual(client.calls, [])

    def test_post_rejects_unsupported_and_missing_files(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as tmp_name:
            bad = Path(tmp_name) / "说明.txt"
            bad.write_text("x", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                zhs.cmd_post(client, parse(["post", str(bad), "--title", "x"]))
            with self.assertRaises(RuntimeError):
                zhs.cmd_post(client, parse(["post", str(Path(tmp_name) / "没有.png"), "--title", "x"]))
        self.assertEqual(client.calls, [])

    def test_post_reports_media_count_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            image, clip = self._make_files(Path(tmp_name))
            client = FakeClient()
            client.responses.append({"id": "entry-2", "title": "x", "preview_media": [{"id": "m1"}]})
            args = parse(["post", str(image), str(clip), "--title", "x"])
            with self.assertRaises(RuntimeError):
                zhs.cmd_post(client, args)

    def test_post_content_file(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            image, _ = self._make_files(Path(tmp_name))
            content = Path(tmp_name) / "正文.txt"
            content.write_text("来自文件", encoding="utf-8")
            client = FakeClient()
            client.responses.append({"id": "entry-3", "title": "x", "preview_media": [{"id": "m1"}]})
            args = parse(["post", str(image), "--title", "x", "--content-file", str(content)])
            with mock.patch("builtins.print"):
                zhs.cmd_post(client, args)
            self.assertEqual(client.calls[0][2]["fields"]["content"], "来自文件")


class ParserEdgeTest(unittest.TestCase):
    def test_group_command_without_subcommand_shows_help(self):
        for command in ("memo", "tag"):
            with self.assertRaises(SystemExit) as context, mock.patch("builtins.print"):
                zhs.main([command])
            self.assertEqual(context.exception.code, 0)


class ConnectionTest(unittest.TestCase):
    def test_resolve_connection_edition_defaults(self):
        args = parse(["status"])
        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch.object(zhs, "resolve_ca_file", side_effect=lambda path: path / "ca.pem"):
                port, ca = zhs.resolve_connection(args)
        self.assertEqual(port, 48180)
        self.assertEqual(ca.parts[-2], "https")
        self.assertIn("Collection", ca.parts)

    def test_resolve_connection_user_edition(self):
        args = parse(["status", "--edition", "user"])
        with mock.patch.dict("os.environ", {}, clear=True):
            with mock.patch.object(zhs, "resolve_ca_file", side_effect=lambda path: path / "ca.pem"):
                port, ca = zhs.resolve_connection(args)
        self.assertEqual(port, 48184)
        self.assertIn("CollectionUser", ca.parts)


if __name__ == "__main__":
    unittest.main()
