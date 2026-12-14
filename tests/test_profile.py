from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_profile_readme, dashboard


class ReadmeChecksTest(unittest.TestCase):
    def test_accepts_valid_local_assets_and_anchors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "assets").mkdir()
            (root / "assets/card.svg").write_text("<svg />", encoding="utf-8")
            text = '''
<a id="tentang"></a>
<h2>Tentang Saya</h2>
<h2>Tech Stack</h2>
<h2>Proyek Unggulan</h2>
<h2>Website Live</h2>
<h2>Mari Terhubung</h2>
<a href="#tentang">Tentang</a>
<img src="./assets/card.svg" alt="kartu">
'''
            errors, warnings = check_profile_readme.analyze(text, root=root)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_detects_missing_file_and_anchor(self):
        text = '''
<h2>Tentang Saya</h2><h2>Tech Stack</h2>
<h2>Proyek Unggulan</h2><h2>Website Live</h2>
<h2>Mari Terhubung</h2>
<a href="#missing">Bagian hilang</a>
<img src="./not-here.svg" alt="hilang">
'''
        errors, _ = check_profile_readme.analyze(text)
        self.assertTrue(any("Anchor lokal tidak ditemukan" in error for error in errors))
        self.assertTrue(any("Referensi lokal tidak ditemukan" in error for error in errors))

    def test_detects_unbalanced_html_tags(self):
        text = "<p>belum tutup"
        errors, _ = check_profile_readme.analyze(text)
        self.assertTrue(any("Tag <p> tidak seimbang" in error for error in errors))

    @patch("scripts.check_profile_readme._probe_url", return_value=("https://example.com", "HTTP 404"))
    def test_external_link_check_reports_unavailable_links(self, probe):
        text = '''
<h2>Tentang Saya</h2><h2>Tech Stack</h2>
<h2>Proyek Unggulan</h2><h2>Website Live</h2>
<h2>Mari Terhubung</h2>
<a href="https://example.com">tautan</a>
'''
        errors, warnings = check_profile_readme.analyze(text, check_external=True)
        self.assertTrue(any("HTTP 404" in error for error in errors))
        self.assertEqual(warnings, [])
        probe.assert_called_once_with("https://example.com")


class DashboardTest(unittest.TestCase):
    def test_dashboard_uses_named_jakarta_timezone(self):
        self.assertEqual(dashboard.WIB.key, "Asia/Jakarta")

    @patch("scripts.dashboard.urllib.request.urlopen")
    def test_graphql_json_request_has_content_type(self, urlopen):
        urlopen.return_value.__enter__.return_value.read.return_value = b'{"data":{}}'
        dashboard.api("https://api.github.com/graphql", {"query": "{}"})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.get_method(), "POST")

    @patch("scripts.dashboard.api")
    def test_repository_listing_paginates_until_last_page(self, api):
        first_page = [{"name": f"repo-{n}"} for n in range(100)]
        last_page = [{"name": "repo-100"}]
        api.side_effect = [first_page, last_page]
        repos = dashboard.get_all_repos()
        self.assertEqual(len(repos), 101)
        self.assertIn("page=1", api.call_args_list[0].args[0])
        self.assertIn("page=2", api.call_args_list[1].args[0])

    @patch("scripts.dashboard.api")
    def test_language_distribution_is_byte_weighted_and_fork_excluded(self, api):
        own = {
            "fork": False, "stargazers_count": 2, "has_pages": True,
            "languages_url": "https://api.github.com/repos/test/own/languages",
        }
        fork = {
            "fork": True, "stargazers_count": 100, "has_pages": True,
            "languages_url": "https://api.github.com/repos/test/fork/languages",
        }

        def response(url, data=None):
            if url.endswith("/users/superrrkyy"):
                return {"public_repos": 2, "followers": 3}
            if "page=1" in url:
                return [own, fork]
            if "languages" in url:
                return {"Python": 75, "HTML": 25} if "/own/" in url else {"JavaScript": 999}
            if url.endswith("/graphql"):
                return {"data": {"user": {"contributionsCollection": {"contributionCalendar": {"totalContributions": 5}}}}}
            raise AssertionError(url)

        api.side_effect = response
        with tempfile.TemporaryDirectory() as directory, patch.object(dashboard, "OUT", directory):
            stats = dashboard.get_stats()
        self.assertEqual(stats["stars"], 2)
        self.assertEqual(stats["live"], 1)
        self.assertEqual(stats["langs"], [("Python", 0.75), ("HTML", 0.25)])
        self.assertEqual(stats["contrib"], 5)

    def test_fresh_stats_cache_avoids_repeat_api_calls(self):
        cached = {"repos": 1, "stars": 2, "followers": 3, "contrib": 4, "live": 1, "langs": [["Python", 1.0]]}
        with tempfile.TemporaryDirectory() as directory, patch.object(dashboard, "OUT", directory):
            dashboard.write_stats_cache(cached)
            with patch("scripts.dashboard.api") as api:
                stats = dashboard.get_stats()
        api.assert_not_called()
        self.assertEqual(stats, cached)


if __name__ == "__main__":
    unittest.main()
