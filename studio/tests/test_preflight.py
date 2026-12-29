import json
import sys
import unittest
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import preflight


class PreflightTests(unittest.TestCase):
    def test_explicit_account_quota_reset_uses_numeric_timezone(self):
        message = "HTTP 429 AccountQuotaExceeded. It will reset at 2026-12-04 05:42:28 +0800 CST"
        self.assertEqual(preflight.account_quota_reset({"code": "RATE_LIMIT", "message": message}), 1796334148)
        self.assertEqual(preflight.account_quota_reset({
            "code": "AccountQuotaExceeded", "message": "It will reset at 2026-12-03 21:42:28 +00:00 UTC",
        }), 1796334148)

    def test_quota_reset_rejects_generic_limits_and_malformed_timestamps(self):
        examples = [
            None,
            {"code": "RATE_LIMIT", "message": "HTTP 429: too many requests"},
            {"code": "RATE_LIMIT", "message": "HTTP 429. It will reset at 2026-12-04 05:42:28 +0800"},
            {"code": "AccountQuotaExceeded", "message": "Retry after 60 seconds"},
            {"code": "AccountQuotaExceeded", "message": "It will reset at 2026-02-30 05:42:28 +0800"},
            {"code": "AccountQuotaExceeded", "message": "It will reset at 2026-12-04 05:42:28 CST"},
            {"code": "AccountQuotaExceeded", "message": "It will reset at 2026-12-04 05:42:28 +2500"},
            {"code": "AccountQuotaExceeded", "message": "It will reset at 2026-12-04 05:42:28 +08000"},
            {"code": "AccountQuotaExceeded", "message": "It will reset at 2026-12-04 05:42:28 +0800:99"},
            {"code": "AccountQuotaExceeded", "message": 1796334148},
        ]
        for error in examples:
            with self.subTest(error=error):
                self.assertIsNone(preflight.account_quota_reset(error))

    def test_unrelated_key_does_not_enable_selected_image_backend(self):
        result = preflight.image_capability({"IMAGE_BACKEND": " Google ", "OPENAI_API_KEY": "private-value"})
        self.assertEqual(result["backend"], "gemini")
        self.assertTrue(result["openai"])
        self.assertFalse(result["ready"])
        self.assertFalse(result["reference_edit"])
        self.assertEqual(result["reason"], "missing_backend_credentials")
        self.assertNotIn("private-value", json.dumps(result))

    def test_ark_agent_plan_requires_its_dedicated_key(self):
        settings = {"IMAGE_BACKEND": "Seedream", "ARK_API_KEY": "different-account",
                    "VOLCENGINE_BASE_URL": "https://ark.cn-beijing.volces.com/api/plan/v3"}
        self.assertFalse(preflight.image_capability(settings)["ready"])
        result = preflight.image_capability({**settings, "VOLCENGINE_API_KEY": "configured"})
        self.assertTrue(result["ready"])
        self.assertTrue(result["reference_edit"])

    def test_las_can_generate_images_but_cannot_edit_a_reference(self):
        settings = {"IMAGE_BACKEND": "volcengine", "LAS_API_KEY": "configured"}
        result = preflight.image_capability(settings)
        self.assertTrue(result["ready"])
        self.assertFalse(result["reference_edit"])
        bad_endpoint = preflight.image_capability({**settings, "VOLCENGINE_BASE_URL": "incomplete"})
        self.assertEqual(bad_endpoint["reason"], "invalid_endpoint")

    def test_forwarded_providers_and_unknown_names(self):
        for backend, key in (("tokenhub", "TOKENHUB_API_KEY"), ("minimaxi", "MINIMAX_API_KEY")):
            with self.subTest(backend=backend):
                self.assertTrue(preflight.image_capability({"IMAGE_BACKEND": backend, key: "configured"})["ready"])
        unknown = preflight.image_capability({"IMAGE_BACKEND": "do-not-publish-this"})
        self.assertIsNone(unknown["backend"])
        self.assertEqual(unknown["reason"], "unsupported_backend")

    def test_visual_review_and_narration_depend_on_the_production_route(self):
        settings = {"imageUsage": ["ai"], "visualReview": True, "narrationAudio": True}
        capabilities = dict(image_gen_ready=False, renderer_ready=True, model_can_read_images=False, narration_ready=False)
        result = preflight.option_issues(settings, **capabilities)
        self.assertEqual(set(result), set(settings))
        self.assertIn("模型", result["visualReview"])
        self.assertFalse(preflight.option_issues({}, **capabilities))
        self.assertFalse(preflight.option_issues(settings, **dict.fromkeys(capabilities, True)))


if __name__ == "__main__":
    unittest.main()
