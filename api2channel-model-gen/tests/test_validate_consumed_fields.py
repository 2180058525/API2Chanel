#!/usr/bin/env python3
"""Unit tests for validate_consumed_fields origin rules."""

from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from validate_consumed_fields import validate_consumed_fields


def sample() -> dict:
    return {
        "selected_apis": {
            "get_chat": {
                "path": "/open-apis/im/v1/chats/{chat_id}",
                "response_nesting": "data.chat_status",
                "consumed_fields": {
                    "chat_id": {
                        "in": "path",
                        "path": "{chat_id}",
                        "type": "string",
                        "required": True,
                    },
                    "chat_status": {
                        "in": "response",
                        "path": "data.chat_status",
                        "type": "string",
                        "required": True,
                    },
                },
            }
        }
    }


class ValidateConsumedFieldsTest(unittest.TestCase):
    def test_valid_sample(self):
        self.assertEqual(validate_consumed_fields(sample()), [])

    def test_missing_in_fails(self):
        data = sample()
        del data["selected_apis"]["get_chat"]["consumed_fields"]["chat_id"]["in"]
        errors = validate_consumed_fields(data)
        self.assertTrue(any("missing required 'in'" in e for e in errors))

    def test_path_origin_with_response_pointer_fails(self):
        data = sample()
        data["selected_apis"]["get_chat"]["consumed_fields"]["chat_id"] = {
            "in": "path",
            "path": "data.chat_id",
            "required": True,
        }
        errors = validate_consumed_fields(data)
        self.assertTrue(any("response-body pointer" in e for e in errors))

    def test_response_origin_with_placeholder_fails(self):
        data = sample()
        data["selected_apis"]["get_chat"]["consumed_fields"]["chat_id"] = {
            "in": "response",
            "path": "{chat_id}",
            "required": True,
        }
        errors = validate_consumed_fields(data)
        self.assertTrue(any("URL template placeholder" in e for e in errors))

    def test_implicit_nesting_with_response_origin_fails(self):
        data = sample()
        data["selected_apis"]["get_chat"]["response_nesting"] = (
            "data.chat_status, data.chat_id (implicit path)"
        )
        data["selected_apis"]["get_chat"]["consumed_fields"]["chat_id"]["in"] = "response"
        data["selected_apis"]["get_chat"]["consumed_fields"]["chat_id"]["path"] = "data.chat_id"
        errors = validate_consumed_fields(data)
        self.assertTrue(any("marks a field implicit" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
