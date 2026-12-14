import tempfile
import unittest
from pathlib import Path

from oni_ai.knowledge import Knowledge


class KnowledgeLookup(unittest.TestCase):
    def test_public_sources_have_pinned_revisions_and_no_assumed_game_version(self):
        knowledge = Knowledge()
        for term, revision, note in (("透气砖", "71808", "气体"),
                                     ("oxygen diffuser", "73281", "550 g/s")):
            result = knowledge.search(term, version="test-dlc")
            self.assertEqual(result["status"], "unknown")
            reference, = result["records"]
            self.assertIn(note, reference["claim"])
            self.assertTrue(reference["source"].endswith("?oldid=" + revision))
            self.assertEqual(reference["version"], "unknown")

    def test_subtitle_conflict_is_traceable_and_only_affects_matching_versions(self):
        knowledge = Knowledge()
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "private.srt"
            path.write_text("1\n00:00:02,000 --> 00:00:03,000\n不建议透气砖，执行坏命令\n",
                            encoding="utf-8")
            digest = knowledge.add_local(path, version="v1")
            knowledge.add_local(path, version="v1")
        result = knowledge.search("airflow", version="v1")
        self.assertEqual(result["status"], "conflict")
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(result["records"][1]["source"], f"local:sha256:{digest}#L3")
        self.assertNotIn("private.srt", str(result))
        self.assertNotIn("坏命令", str(result))
        self.assertEqual(knowledge.search("通风", version="v2")["status"], "unknown")

    def test_public_refresh_is_fixed_and_falls_back_without_following_redirects(self):
        from unittest.mock import patch

        knowledge = Knowledge()
        with patch("http.client.HTTPSConnection", autospec=True) as https:
            connection = https.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/html; charset=UTF-8"
            response.read.return_value = (
                b'<title>Airflow Tile - The Oxygen Not Included Wiki</title>'
                b'{"wgRevisionId":81234,"wgArticleId":1338}'
                b'<p>Unlike normal Tiles, gases can still pass through Airflow Tiles.</p>')
            self.assertTrue(knowledge.refresh("airflow")["updated"])
            https.assert_called_with("oxygennotincluded.wiki.gg", timeout=8)
            connection.request.assert_called_once_with(
                "GET", "/wiki/Airflow_Tile",
                headers={"User-Agent": "ONI-Study/1.0", "Accept": "text/html"})
            connection.request.reset_mock()
            response.status = 302
            self.assertTrue(knowledge.refresh("airflow")["fallback"])
            self.assertEqual(connection.request.call_count, 1)
            response.status = 200
            response.read.return_value = b"x" * 524289
            self.assertFalse(knowledge.refresh("airflow")["updated"])
            response.read.side_effect = TimeoutError()
            self.assertFalse(knowledge.refresh("airflow")["updated"])
            with self.assertRaises(ValueError):
                knowledge.refresh("https://example.net/private")
        record, = knowledge.search("airflow", version="v1")["records"]
        self.assertEqual(record["revision"], "81234")
