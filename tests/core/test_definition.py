import json
from dataclasses import FrozenInstanceError
from typing import Any

import pytest
from support.definitions import BETWEEN_VERSION, SUITE_VERSION, between_definition

from quollara.core.definition import CheckDefinition, suite_version


class TestCheckDefinition:
    def test_keeps_a_verified_immutable_definition_without_shared_mutable_state(
        self,
    ) -> None:
        source = between_definition()
        definition = CheckDefinition.from_dict(source)
        source["definition"]["fields"].clear()
        exported = definition.to_dict()
        exported["definition"]["fields"].clear()
        assert definition.check_version == BETWEEN_VERSION
        assert definition.to_dict() == between_definition()
        with pytest.raises(FrozenInstanceError):
            definition.revision = 2  # type: ignore[misc]

    @pytest.mark.parametrize("revision", [True, 1.0, 0, -1, 2**63, "1"])
    def test_rejects_invalid_revisions(self, revision: Any) -> None:
        row = between_definition()
        row["revision"] = revision
        with pytest.raises(ValueError, match="Invalid check definition"):
            CheckDefinition.from_dict(row)

    @pytest.mark.parametrize(
        "change", ["hash", "value", "node", "field", "ir_revision", "missing", "extra"]
    )
    def test_rejects_malformed_or_tampered_definitions(self, change: str) -> None:
        row = between_definition()
        body = row["definition"]
        match change:
            case "hash":
                row["check_version"] = "0" * 64
            case "value":
                body["fields"]["high"] = 200
            case "node":
                body["computes"]["rows"]["node"] = "PRIVATE_VALUE"
            case "field":
                body["fields"]["PRIVATE_FIELD"] = "PRIVATE_VALUE"
            case "ir_revision":
                body["ir_revision"] = 2
            case "missing":
                del body["computes"]
            case "extra":
                row["PRIVATE_KEY"] = "PRIVATE_VALUE"
        with pytest.raises(ValueError, match="check definition") as caught:
            CheckDefinition.from_dict(row)
        assert "PRIVATE" not in str(caught.value)

    @pytest.mark.parametrize(
        ("body", "words"),
        [
            ("{", "body must be JSON text"),
            ("null", "body must hold ir_revision, fields, computes and failing_rows"),
            ("{}", "body must hold ir_revision, fields, computes and failing_rows"),
            (
                '{"computes":{},"failing_rows":null,"fields":{},"ir_revision":0}',
                "body must hold ir_revision, fields, computes and failing_rows",
            ),
            (
                '{"computes":{},"failing_rows":null,"fields":{"x":NaN},'
                '"ir_revision":1}',
                "body must be strict JSON",
            ),
            (
                '{"computes":{},"failing_rows":null,"fields":{"x":"\ud800"},'
                '"ir_revision":1}',
                "must be valid Unicode",
            ),
        ],
    )
    def test_rejects_malformed_constructor_bodies(self, body: str, words: str) -> None:
        with pytest.raises(ValueError, match=words):
            CheckDefinition("between", 1, body)

    def test_requires_compact_body_text(self) -> None:
        with pytest.raises(ValueError, match="body must be compact JSON text"):
            CheckDefinition(
                "between", 1, json.dumps(between_definition()["definition"])
            )

    def test_the_order_of_keys_changes_neither_version_nor_equality(self) -> None:
        body = between_definition()["definition"]
        written = json.dumps(body, separators=(",", ":"))
        backwards = json.dumps(dict(reversed(body.items())), separators=(",", ":"))
        assert written != backwards
        assert CheckDefinition("between", 1, written) == CheckDefinition(
            "between", 1, backwards
        )
        assert CheckDefinition("between", 1, backwards).body == backwards

    def test_the_version_is_the_hash_of_the_readable_definition(self) -> None:
        row = between_definition()
        body = json.dumps(row["definition"], sort_keys=True, separators=(",", ":"))
        assert CheckDefinition("between", 1, body).check_version == BETWEEN_VERSION
        assert BETWEEN_VERSION == (
            "5edb752ff5cad290c857ed3cee517c9980a6fc58a4df681131f175e920406059"
        )


class TestSuiteVersion:
    def test_pins_the_full_sorted_pairs_and_empty_suite(self) -> None:
        assert suite_version([("between:quantity", BETWEEN_VERSION)]) == SUITE_VERSION
        assert (
            suite_version([])
            == "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        )
        pairs = [("a", BETWEEN_VERSION), ("b", "f" * 64)]
        assert suite_version(pairs) == suite_version(reversed(pairs))
        assert suite_version(pairs) != suite_version(pairs[:1])
        assert suite_version(pairs) != suite_version(
            [("renamed", BETWEEN_VERSION), pairs[1]]
        )

    @pytest.mark.parametrize("version", [None, "", "a" * 63, "A" * 64, "g" * 64])
    def test_missing_or_incomplete_check_versions_are_refused(
        self, version: Any
    ) -> None:
        with pytest.raises(ValueError, match="Every check needs a full SHA-256"):
            suite_version([("known", BETWEEN_VERSION), ("other", version)])
