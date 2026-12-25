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
def test_a_javascript_change_that_only_parses_as_a_whole(repo):
    before = "const on = true;\nexports.a = on ? {\n  b: 1,\n} : false;\n"
    after = "const on = true;\nexports.a = on && {\n  b: 1,\n};\n"
    test = 'const m = require("./m.js");\nif (m.a.b !== 1) throw new Error("b");\n'
    files = {"m.js": after, "m.test.js": test}
    assert verdicts(repo, {"m.js": before}, files, "node m.test.js") == {
        "undo these 2 parts together, because none of them works alone": "unnoticed",
    }


RUST_AFTER = """\
use std::fmt;

pub struct Pair<'a> {
    left: &'a str,
}

impl<'a> Pair<'a> {
    /// Doubles.
    #[inline]
    pub fn size(&self) -> usize {
        self.left.len() * 2
    }

    pub fn check<F>(&self, test: F) -> Result<Vec<u8>, String>
    where
        F: Fn(&str) -> bool,
    {
        if test(self.left) { Ok(vec![1]) } else { Err("no".to_string()) }
    }

    pub const fn limit() -> u8 { 7 }
}

impl fmt::Display for Pair<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.left)
    }
}

pub fn pair<'a>(left: &'a str) -> Pair<'a> {
    Pair { left }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all() {
        let pair = pair("ab");
        assert_eq!(pair.size(), 4);
        assert!(pair.check(|text| text == "ab").is_ok());
        Pair::limit();
        let _ = pair.to_string();
    }
}
"""


@needs["cargo"]
def test_new_rust_functions(repo):
    """The code warns about nothing, or it would not compile."""
    before = {
        "Cargo.toml": '[package]\nname = "m"\nversion = "0.1.0"\nedition = "2021"\n',
        ".gitignore": "target\nCargo.lock\n",
        "src/lib.rs": "#![deny(warnings)]\nmod pair;\npub use pair::*;\n",
        "src/pair.rs": "",
    }
    after = {"src/pair.rs": RUST_AFTER}
    assert verdicts(repo, before, after, "cargo test --offline --lib") == {
        "empty the new function size()": "noticed",
        "empty the new function check()": "noticed",
        "empty the new function limit()": "unnoticed",
        "empty the new function fmt()": "unnoticed",
        "empty the new function pair()": "noticed",
    }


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
        "empty the new function limit()": "unnoticed",
    }
