"""Real compilers and test runners judge what revertest does to other languages than Python."""

import shutil

import pytest

from revertest.probes import build_plan
from revertest.runner import Settings, check

needs = {
    name: pytest.mark.skipif(shutil.which(name) is None, reason=f"needs {name}")
    for name in ("go", "node", "cargo")
}


def verdicts(repo, before, after, command):
    base = repo.commit(before)
    head = repo.commit(after)
    plan = build_plan(repo.path, base, head)
    results = check(repo.path, head, plan.probes, Settings(command))
    return {result.probe.title: result.verdict for result in results}


GO_BEFORE = "package m\n\nfunc Old() int {\n\treturn 1\n}\n"
GO_AFTER = """\
package m

import (
	"errors"
	"strings"
)

type T struct {
	name string
}

func (t *T) Name() string { return t.name }

func Split(text string) (string, []string, error) {
	parts := strings.Split(text, ",")
	if len(parts) == 1 {
		return "", nil, errors.New("one part")
	}
	return parts[0], parts[1:], nil
}

func Unchecked(
	f func(int) (int, error),
) (result interface{ Error() string }) {
	_, err := f(1)
	return err
}

func Old() int {
	return 1
}
"""
GO_TEST = """\
package m

import "testing"

func TestAll(t *testing.T) {
	if (&T{"a"}).Name() != "a" {
		t.Fatal("name")
	}
	if first, rest, err := Split("a,b"); first != "a" || len(rest) != 1 || err != nil {
		t.Fatal("split")
	}
	Unchecked(func(int) (int, error) { return 1, nil })
}
"""


@needs["go"]
def test_go(repo):
    before = {"go.mod": "module example.com/m\n\ngo 1.18\n", "m.go": GO_BEFORE}
    after = {"m.go": GO_AFTER, "m_test.go": GO_TEST}
    assert verdicts(repo, before, after, "go test ./...") == {
        "empty the new function T.Name()": "noticed",
        "empty the new function Split()": "noticed",
        "empty the new function Unchecked()": "unnoticed",
    }


@needs["go"]
def test_a_go_change_that_only_compiles_as_a_whole(repo):
    before = "package m\n\nfunc F() int {\n\tx := 1\n\tg()\n\treturn x\n}\n\nfunc g() {}\n"
    after = before.replace("x := 1", "x := []int{1}").replace("return x", "return x[0]")
    test = 'package m\n\nimport "testing"\n\nfunc TestF(t *testing.T) { F() }\n'
    files = {"go.mod": "module example.com/m\n\ngo 1.18\n", "m.go": before}
    assert verdicts(repo, files, {"m.go": after, "m_test.go": test}, "go test ./...") == {
        "undo these 2 parts together, because none of them works alone": "unnoticed",
    }


JS_AFTER = """\
export const start = 1;

export function tested(a) {
  return a + start;
}

export const called = async (a) => {
  return a;
};

export class Box {
  get size() {
    return 5;
  }

  unused(a = {}) {
    return a;
  }
}
"""
JS_TEST = """\
import assert from "node:assert";
import { Box, called, tested } from "./m.mjs";

assert.equal(tested(1), 2);
assert.equal(new Box().size, 5);
called(1);
"""


@needs["node"]
def test_javascript(repo):
    before = {"m.mjs": "export const start = 1;\n"}
    after = {"m.mjs": JS_AFTER, "m.test.mjs": JS_TEST}
    assert verdicts(repo, before, after, "node m.test.mjs") == {
        "empty the new function tested()": "noticed",
        "empty the new function called()": "unnoticed",
        "empty the new function size()": "noticed",
        "empty the new function unused()": "unnoticed",
    }


@needs["node"]
def test_a_missing_javascript_export_proves_nothing(repo):
    after = {
        "m.mjs": "export const start = 1;\nexport const limit = 5;\n",
        "m.test.mjs": 'import { limit } from "./m.mjs";\n',
    }
    before = {"m.mjs": "export const start = 1;\n"}
    assert verdicts(repo, before, after, "node m.test.mjs") == {"remove 1 line": "inconclusive"}


@needs["node"]
def test_javascript_that_does_not_parse_proves_nothing(repo):
    """The brackets match, but the first line alone only makes sense in the new version."""
    before = {"m.js": "const a = 1\n  ? 2\n  : 3;\nconst b = 0;\nexports.a = a;\n"}
    after = {
        "m.js": "const a = [1,\n  2][1];\nconst b = 0;\nexports.a = a;\n",
        "m.test.js": 'require("node:test")("a", () => require("./m.js").a);\n',
    }
    results = verdicts(repo, before, after, "node --test")
    assert "noticed" not in results.values(), results


@needs["cargo"]
def test_rust(repo):
    keep = "\npub fn keep() {}\n"
    test = (
        "\n#[cfg(test)]\nmod tests {\n    #[test]\n    fn all() {\n        super::f(1);\n    }\n}\n"
    )
    before = "pub fn f(a: u8) -> u8 {\n    a\n}\n" + keep + test
    after = before.replace("    a\n", "    a.max(limit())\n").replace(
        keep, keep + "\nfn limit() -> u8 {\n    7\n}\n"
    )
    files = {
        "Cargo.toml": '[package]\nname = "m"\nversion = "0.1.0"\nedition = "2021"\n',
        ".gitignore": "target\nCargo.lock\n",
        "src/lib.rs": before,
    }
    assert verdicts(repo, files, {"src/lib.rs": after}, "cargo test --offline") == {
        "put the old code back": "unnoticed",
        "remove 4 lines": "inconclusive",
    }
