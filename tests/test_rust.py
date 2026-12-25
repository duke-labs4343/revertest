import pytest

from revertest import brace_source, rust_source
from revertest.probes import build_plan


def plan_for(repo, before, after, name="src/lib.rs"):
    base = repo.commit({"README.md": "start\n", name: before})
    head = repo.commit({name: after})
    return build_plan(repo.path, base, head)


def titles(plan):
    return [(probe.kind, probe.label, probe.title) for probe in plan.probes]


@pytest.mark.parametrize(
    ("signature", "stub"),
    [
        ("fn f() {", "return;"),
        ("pub(crate) const fn f(a: u8) -> usize {", "return 0;"),
        ("pub fn f<F: Fn(u8) -> Vec<u8>>(g: F) -> bool {", "return false;"),
        ("async fn f(a: &str) -> String {", "return String::new();"),
        ("fn f<'a>(a: &'a str, b: &'a str) -> &'a str {", 'return "";'),
        ("fn f(a: [u8; 4]) -> Option<(u8, char)> {", "return None;"),
        ("fn f() -> io::Result<()> {", "return Ok(());"),
        ("fn f() -> Result<(), Box<dyn Error>> {", "return Ok(());"),
        ("fn f() -> fmt::Result {", "return Ok(());"),
        ("fn f() -> Result<u8, String> {", "unimplemented!()"),
        ("unsafe extern \"C\" fn f() -> *const u8 {", "unimplemented!()"),
        ("fn f() -> impl Iterator<Item = u8> {", "unimplemented!()"),
        ("fn f(c: char) -> u8 where char: From<u8> {", "return 0;"),
    ],
)  # fmt: skip
def test_hollow(signature, stub):
    source = f"{signature}\n    work(')', '\\'');\n}}\n".encode()
    (function,) = brace_source.functions(source, "rust")
    result = brace_source.hollow(source, function).decode()
    assert result == source.decode().replace("{\n", f"{{ if true {{ {stub} }}\n")
    assert function.name == "f"


def test_a_body_that_opens_below_the_signature():
    source = b"fn f<T>(\n    a: T,\n) -> Vec<T>\nwhere\n    T: Copy,\n{\n    vec![a]\n}\n"
    (function,) = brace_source.functions(source, "rust")
    expected = source.replace(b"\n{\n", b"\n{ if true { return Vec::new(); }\n")
    assert brace_source.hollow(source, function) == expected


@pytest.mark.parametrize(
    "source",
    ["fn f(a: u8) -> [u8; 2];\n", "fn f() {}\n", "struct F(u8);\n", "fn f() {\n    // no\n}\n"],
)
def test_what_has_no_body_to_empty(source):
    assert brace_source.functions(source.encode(), "rust") == ()


TESTS = "#[cfg(test)]\nmod tests {\n    #[test]\n    fn a() {\n        super::f();\n    }\n}\n"


def test_tests_in_the_same_file_are_left_out(repo):
    before = "pub fn f() -> u8 {\n    1\n}\n\n" + TESTS
    after = before.replace("    1\n", "    2\n").replace("super::f();", "assert!(super::f() > 1);")
    plan = plan_for(repo, before, after)
    assert titles(plan) == [("revert", "2", "put the old code back")]
    assert [skipped.reason for skipped in plan.skipped] == ["test code"]


def test_new_code_is_told_apart_from_the_tests_below_it(repo):
    before = "pub fn f() {\n    g();\n}\n"
    new = "\n/// Doubles.\n#[inline]\npub fn h(a: u8) -> u8 {\n    a * 2\n}\n\n"
    plan = plan_for(repo, before, before + new + TESTS)
    assert titles(plan) == [("hollow", "7-9", "empty the new function h()")]
    assert plan.probes[0].content.decode().endswith(TESTS)
    assert plan.skipped == []


def test_removed_tests_are_left_out(repo):
    code = "pub fn f() {\n    g();\n}\n\n"
    assert plan_for(repo, code + TESTS, code).skipped[0].reason == "test code"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("#[test]\nfn a() {\n    b();\n}\nfn c() {}\n", {1, 2, 3, 4}),
        ("#[cfg(test)]\nmod tests;\nmod a;\n", {1, 2}),
        ("#[cfg(all(test, unix))]\nuse a::B;\nuse c;\n", {1, 2}),
        ("#[tokio::test]\n#[ignore]\n// Why.\nasync fn a() { b(); }\nc();\n", {1, 2, 3, 4}),
        ("#[cfg(not(test))]\nfn a() {\n    b();\n}\n", set()),
        ("#[test]\n", set()),
    ],
)
def test_where_tests_are(source, expected):
    assert rust_source.test_lines(source.encode()) == expected


@pytest.mark.parametrize("name", ["src/tests.rs", "app/tests.py", "test.js"])
def test_files_that_are_just_called_tests(repo, name):
    plan = plan_for(repo, "a();\n", "b();\n", name)
    assert (plan.probes, plan.skipped[0].reason) == ([], "test file")


@pytest.mark.parametrize(
    ("before", "after", "same"),
    [
        ("f(a,\n  b);\n", "f(a, b);\n", True),
        ("fn f<'a>(a: &'a u8,\n  b: &'a u8) {}\n", "fn f<'a>(a: &'a u8, b: &'a u8) {}\n", True),
        ("f('a', ' ');\n", "f('a', '_');\n", False),
        ("#[derive(A, B)]\nstruct C;\n", "#[derive(\n  A,\n  B\n)]\nstruct C;\n", True),
        ('f("a\n  b");\n', 'f("a\n    b");\n', False),
    ],
)
def test_layout(repo, before, after, same):
    assert bool(plan_for(repo, before, after).probes) is not same


@pytest.mark.parametrize(
    ("line", "names"),
    [
        ("let mut a = b;", {"a"}),
        ("let (a, mut b) = c;", {"a", "b"}),
        ("if let Some(a) = b {", {"a"}),
        ("for (a, b) in c.d() {", {"a", "b"}),
        ("pub const fn a(b: u8) {", {"a"}),
        ("pub use a::b::{C, D as E, self};", {"C", "E"}),
        ("use a::b;", {"b"}),
        ("c.map(|a, b| d);", {"a", "b"}),
        ("Some(a) => b,", {"a"}),
        ("pub struct A;", {"A"}),
        ("return a;", set()),
    ],
)
def test_names_that_a_line_introduces(line, names):
    assert rust_source.declared(line) == names


def test_a_name_is_undone_with_its_uses(repo):
    before = "fn f() {\n    a(1);\n    b();\n    c(2);\n}\n"
    after = "fn f() {\n    let n = 5;\n    a(1);\n    b();\n    c(n);\n}\n"
    plan = plan_for(repo, before, after)
    assert [probe.content.decode() for probe in plan.probes] == [
        before,
        after.replace("c(n)", "c(2)"),
    ]
