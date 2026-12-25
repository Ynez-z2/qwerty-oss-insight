from collections import Counter

import libcst as cst
import pytest

from ossinsight.ast_analysis import (
    analyze_repository_fixes,
    compare_node_counts,
    count_node_types,
    decode_python_source,
    is_test_path,
)
from ossinsight.miner import mine_repository
from ossinsight.models import RepositorySnapshot


def test_count_semantic_nodes_ignores_whitespace():
    counts = count_node_types("def f(x):\n    return x + 1\n")
    assert counts["FunctionDef"] == 1
    assert counts["Parameters"] == 1
    assert counts["Param"] == 1
    assert counts["Return"] == 1
    assert counts["BinaryOperation"] == 1
    assert counts["Name"] == 3
    assert "Newline" not in counts
    assert "Whitespace" not in counts


def test_compare_node_counts_uses_signed_net_change():
    result = compare_node_counts(Counter({"Name": 2}), Counter({"Name": 2, "Call": 1}))
    assert result["Call"] == (0, 1, 1, 0, 1, 1)
    assert result["Name"] == (2, 2, 0, 0, 0, 0)
    result = compare_node_counts(Counter({"If": 2}), Counter({"If": 1}))
    assert result["If"] == (2, 1, 0, 1, -1, 1)


def test_invalid_python_raises_parser_error():
    with pytest.raises(cst.ParserSyntaxError):
        count_node_types("def broken(:\n")


def test_decode_python_source_respects_encoding_cookie():
    source = "# -*- coding: latin-1 -*-\nname = 'caf\xe9'\n".encode("latin-1")
    assert "café" in decode_python_source(source)


def test_test_path_rules():
    assert is_test_path("tests/test_client.py")
    assert is_test_path("src/testing/helpers.py")
    assert is_test_path("requests/api.py") is False


def test_fix_commit_ast_end_to_end(small_repository):
    path = small_repository["path"]
    snapshot = RepositorySnapshot(
        run_id="test-run",
        name="demo",
        url=str(path),
        rev="main",
        local_path=str(path),
        head_sha=small_repository["second_sha"],
    )
    mined = mine_repository(
        snapshot,
        since="2020-01-01T00:00:00+00:00",
        until="2026-12-20T23:59:59+00:00",
    )
    fixes = [record for record in mined.commits if record.is_fix]
    result = analyze_repository_fixes(snapshot, fixes)
    assert result.stats["selected_fix_commits"] == 1
    assert result.stats["analyzed_files"] == 1
    assert result.stats["parse_failures"] == 0
    call = next(change for change in result.changes if change.node_type == "Call")
    assert call.increase == 1
    assert call.path == "module.py"
    assert result.files[0].status == "ok"
