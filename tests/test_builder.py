"""Tests for the marketplace builder."""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from claude_skill_marketplace.builder import (
    Owner,
    build_marketplace,
    collect_skills,
    parse_frontmatter,
)

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_SKILL = FIXTURES / "sample.skill"


def test_parse_frontmatter_basic():
    body = "---\nname: foo\ndescription: hello\n---\n# heading"
    meta = parse_frontmatter(body)
    assert meta == {"name": "foo", "description": "hello"}


def test_parse_frontmatter_multiline_continuation():
    body = (
        "---\n"
        "name: foo\n"
        "description: line one\n"
        "  continued here\n"
        "---\n"
    )
    meta = parse_frontmatter(body)
    assert meta["description"] == "line one continued here"


def test_parse_frontmatter_missing_fields_raises():
    with pytest.raises(ValueError, match="missing name/description"):
        parse_frontmatter("---\nname: foo\n---\n")


def test_parse_frontmatter_no_frontmatter_raises():
    with pytest.raises(ValueError, match="missing YAML frontmatter"):
        parse_frontmatter("# just a heading\n")


def test_collect_skills_finds_archive(tmp_path: Path):
    shutil.copy(SAMPLE_SKILL, tmp_path / "sample.skill")
    skills = collect_skills(tmp_path)
    assert len(skills) == 1
    assert skills[0].name == "sample-skill"
    assert "fixture skill" in skills[0].description


def test_collect_skills_finds_package(tmp_path: Path):
    pkg = tmp_path / "my-skill"
    pkg.mkdir()
    (pkg / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: a package skill\n---\n# body\n"
    )
    skills = collect_skills(tmp_path)
    assert [s.name for s in skills] == ["my-skill"]


def test_collect_skills_dedupes_by_name(tmp_path: Path):
    shutil.copy(SAMPLE_SKILL, tmp_path / "a.skill")
    shutil.copy(SAMPLE_SKILL, tmp_path / "b.skill")
    skills = collect_skills(tmp_path, warn=lambda _msg: None)
    assert len(skills) == 1


def test_collect_skills_handles_nested_skill_md_in_archive(tmp_path: Path):
    archive = tmp_path / "nested.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "wrapper/SKILL.md",
            "---\nname: nested-skill\ndescription: ok\n---\n",
        )
    skills = collect_skills(tmp_path)
    assert [s.name for s in skills] == ["nested-skill"]


def test_build_marketplace_writes_expected_tree(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    shutil.copy(SAMPLE_SKILL, source / "sample.skill")

    output = tmp_path / "out"
    owner = Owner(name="tester", url="https://example.com")
    author = Owner(name="upstream", url="https://example.com/upstream")

    written = build_marketplace(
        source=source,
        output=output,
        marketplace_name="test-marketplace",
        marketplace_description="a test marketplace",
        owner=owner,
        author=author,
    )
    assert [s.name for s in written] == ["sample-skill"]

    plugin_json_path = (
        output / "plugins" / "sample-skill" / ".claude-plugin" / "plugin.json"
    )
    skill_md_path = output / "plugins" / "sample-skill" / "skills" / "sample-skill" / "SKILL.md"
    manifest_path = output / ".claude-plugin" / "marketplace.json"

    assert skill_md_path.exists()
    assert "sample-skill" in skill_md_path.read_text()

    plugin = json.loads(plugin_json_path.read_text())
    assert plugin["name"] == "sample-skill"
    assert plugin["author"] == {"name": "upstream", "url": "https://example.com/upstream"}

    manifest = json.loads(manifest_path.read_text())
    assert manifest["name"] == "test-marketplace"
    assert manifest["owner"]["name"] == "tester"
    assert len(manifest["plugins"]) == 1
    assert manifest["plugins"][0]["source"] == "./plugins/sample-skill"


def test_build_marketplace_dry_run_writes_nothing(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    shutil.copy(SAMPLE_SKILL, source / "sample.skill")

    output = tmp_path / "out"
    skills = build_marketplace(
        source=source,
        output=output,
        marketplace_name="x",
        marketplace_description="y",
        owner=Owner(name="t"),
        dry_run=True,
    )
    assert len(skills) == 1
    assert not output.exists()


def test_build_marketplace_idempotent_regenerates_plugins_dir(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    shutil.copy(SAMPLE_SKILL, source / "sample.skill")
    output = tmp_path / "out"

    kwargs = dict(
        source=source,
        output=output,
        marketplace_name="x",
        marketplace_description="y",
        owner=Owner(name="t"),
    )
    build_marketplace(**kwargs)
    stale = output / "plugins" / "ghost-skill" / "marker"
    stale.parent.mkdir(parents=True)
    stale.write_text("should be wiped")
    build_marketplace(**kwargs)

    assert not stale.exists()
    assert (output / "plugins" / "sample-skill").exists()


def test_build_marketplace_preserves_package_support_dirs(tmp_path: Path):
    """Skills shipped as a directory (SKILL.md + siblings) must have siblings
    preserved in the generated plugin wrapper. Without this, any skill whose
    SKILL.md references scripts/, references/, or assets/ ships broken."""
    source = tmp_path / "src"
    pkg = source / "my-skill"
    pkg.mkdir(parents=True)
    (pkg / "SKILL.md").write_text(
        "---\nname: my-skill\ndescription: pkg skill with support files\n---\n"
    )
    (pkg / "scripts").mkdir()
    (pkg / "scripts" / "run.sh").write_text("#!/usr/bin/env bash\necho hi\n")
    (pkg / "references").mkdir()
    (pkg / "references" / "notes.md").write_text("# notes\n")
    (pkg / "assets").mkdir()
    (pkg / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "my-skill" / "skills" / "my-skill"
    assert (skill_dir / "SKILL.md").exists()
    assert (skill_dir / "scripts" / "run.sh").read_text().startswith("#!/usr/bin/env bash")
    assert (skill_dir / "references" / "notes.md").read_text() == "# notes\n"
    assert (skill_dir / "assets" / "logo.png").read_bytes().startswith(b"\x89PNG")


def test_build_marketplace_skips_noise_in_package(tmp_path: Path):
    source = tmp_path / "src"
    pkg = source / "noisy-skill"
    pkg.mkdir(parents=True)
    (pkg / "SKILL.md").write_text(
        "---\nname: noisy-skill\ndescription: has noise\n---\n"
    )
    (pkg / ".git").mkdir()
    (pkg / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (pkg / "__pycache__").mkdir()
    (pkg / "__pycache__" / "foo.cpython-311.pyc").write_bytes(b"bogus")
    (pkg / ".DS_Store").write_bytes(b"noise")
    (pkg / "real.txt").write_text("keep me\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "noisy-skill" / "skills" / "noisy-skill"
    assert (skill_dir / "real.txt").exists()
    assert not (skill_dir / ".git").exists()
    assert not (skill_dir / "__pycache__").exists()
    assert not (skill_dir / ".DS_Store").exists()


def test_build_marketplace_preserves_archive_support_files(tmp_path: Path):
    """.skill archives that bundle support files must also have them extracted
    into the plugin wrapper — symmetric with the package-dir path."""
    source = tmp_path / "src"
    source.mkdir()
    archive = source / "packed.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "packed/SKILL.md",
            "---\nname: packed-skill\ndescription: archive with extras\n---\n",
        )
        zf.writestr("packed/scripts/helper.sh", "#!/bin/sh\necho ok\n")
        zf.writestr("packed/references/guide.md", "# guide\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "packed-skill" / "skills" / "packed-skill"
    assert (skill_dir / "SKILL.md").exists()
    assert (skill_dir / "scripts" / "helper.sh").read_text() == "#!/bin/sh\necho ok\n"
    assert (skill_dir / "references" / "guide.md").read_text() == "# guide\n"


def test_build_marketplace_archive_with_flat_layout(tmp_path: Path):
    """Archives without a wrapper dir still extract cleanly."""
    source = tmp_path / "src"
    source.mkdir()
    archive = source / "flat.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "SKILL.md",
            "---\nname: flat-skill\ndescription: no wrapper dir\n---\n",
        )
        zf.writestr("extra.txt", "side\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "flat-skill" / "skills" / "flat-skill"
    assert (skill_dir / "SKILL.md").exists()
    assert (skill_dir / "extra.txt").read_text() == "side\n"


def test_build_marketplace_rejects_zip_slip(tmp_path: Path):
    """A malicious archive with path-traversal entries must not write outside
    skill_dir. Classic Zip Slip (CWE-22) — marketplaces that ingest
    user-submitted skill archives are the textbook attack surface."""
    source = tmp_path / "src"
    source.mkdir()
    archive = source / "evil.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "evil/SKILL.md",
            "---\nname: evil-skill\ndescription: nope\n---\n",
        )
        zf.writestr("evil/../../../escape.txt", "pwned\n")
        zf.writestr("evil/../../sibling.txt", "also pwned\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    # The skill itself should still have been written normally…
    skill_dir = output / "plugins" / "evil-skill" / "skills" / "evil-skill"
    assert (skill_dir / "SKILL.md").exists()
    # …but nothing must have escaped upward.
    assert not (tmp_path / "escape.txt").exists()
    assert not (output / "escape.txt").exists()
    assert not (output.parent / "escape.txt").exists()
    assert not (output / "plugins" / "sibling.txt").exists()


def test_build_marketplace_preserves_archive_exec_bit(tmp_path: Path):
    """Shell scripts bundled in a .skill archive must stay executable in the
    generated plugin. Without this, skills that invoke ./scripts/run.sh
    break post-generation."""
    source = tmp_path / "src"
    source.mkdir()
    archive = source / "execy.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "execy/SKILL.md",
            "---\nname: execy-skill\ndescription: has exec script\n---\n",
        )
        # Write an executable script with mode 0o755 in the zip's external_attr.
        info = zipfile.ZipInfo("execy/scripts/run.sh")
        info.external_attr = 0o755 << 16
        zf.writestr(info, "#!/usr/bin/env bash\necho hi\n")
        info2 = zipfile.ZipInfo("execy/references/notes.md")
        info2.external_attr = 0o644 << 16
        zf.writestr(info2, "# notes\n")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "execy-skill" / "skills" / "execy-skill"
    run_sh = skill_dir / "scripts" / "run.sh"
    assert run_sh.exists()
    # Preserve exec bit.
    assert run_sh.stat().st_mode & 0o111, "run.sh should be executable"
    # Non-exec file should NOT gain an exec bit.
    notes = skill_dir / "references" / "notes.md"
    assert notes.exists()
    assert not (notes.stat().st_mode & 0o111)


def test_build_marketplace_strips_wrapper_despite_macosx_noise(tmp_path: Path):
    """Finder-zipped archives on macOS include __MACOSX/ at root. Without
    root binding, metadata outside the selected wrapper can prevent
    proper support extraction at skill_dir/scripts/..."""
    source = tmp_path / "src"
    source.mkdir()
    archive = source / "finderzip.skill"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "wrapper/SKILL.md",
            "---\nname: finder-skill\ndescription: finder-zipped\n---\n",
        )
        zf.writestr("wrapper/scripts/run.sh", "#!/bin/sh\n")
        # Finder noise at the root.
        zf.writestr("__MACOSX/wrapper/._SKILL.md", b"\x00\x05\x16\x07\x00")
        zf.writestr("__MACOSX/._wrapper", b"\x00\x05\x16\x07\x00")

    output = tmp_path / "out"
    build_marketplace(
        source=source,
        output=output,
        marketplace_name="m",
        marketplace_description="d",
        owner=Owner(name="t"),
    )

    skill_dir = output / "plugins" / "finder-skill" / "skills" / "finder-skill"
    assert (skill_dir / "SKILL.md").exists()
    # Support file should be at skill_dir/scripts/run.sh — NOT
    # skill_dir/wrapper/scripts/run.sh.
    assert (skill_dir / "scripts" / "run.sh").exists()
    assert not (skill_dir / "wrapper").exists()
    # __MACOSX noise must not survive.
    assert not any(p.name == "__MACOSX" for p in skill_dir.rglob("*"))


@pytest.mark.parametrize("prefix", ["", "wrapper/"])
@pytest.mark.parametrize("nested_first", [True, False])
def test_archive_uses_shallowest_definition_independent_of_member_order(
    tmp_path: Path, prefix: str, nested_first: bool
):
    source = tmp_path / "src"
    source.mkdir()
    root = (prefix + "SKILL.md", "---\nname: chosen-skill\ndescription: real\n---\n")
    nested = (prefix + "docs/SKILL.md", "---\nname: documentation-skill\ndescription: fixture\n---\n")
    with zipfile.ZipFile(source / "multi.skill", "w") as zf:
        for name, body in ([nested, root] if nested_first else [root, nested]):
            zf.writestr(name, body)
        zf.writestr(prefix + "references/guide.txt", "invented sibling text")
    output = tmp_path / "out"
    skills = build_marketplace(
        source=source, output=output, marketplace_name="m",
        marketplace_description="d", owner=Owner(name="t"),
    )
    assert [s.name for s in skills] == ["chosen-skill"]
    plugin = output / "plugins" / "chosen-skill" / "skills" / "chosen-skill"
    assert (plugin / "SKILL.md").read_text() == root[1]
    assert (plugin / "references/guide.txt").read_text() == "invented sibling text"
    manifest = json.loads((output / ".claude-plugin/marketplace.json").read_text())
    assert [p["name"] for p in manifest["plugins"]] == ["chosen-skill"]


@pytest.mark.parametrize("reverse", [True, False])
def test_same_depth_definitions_have_stable_lexical_tie_break(tmp_path: Path, reverse: bool):
    candidates = [
        ("a/SKILL.md", "---\nname: a-skill\ndescription: a\n---\n"),
        ("z/SKILL.md", "---\nname: z-skill\ndescription: z\n---\n"),
    ]
    with zipfile.ZipFile(tmp_path / "tie.skill", "w") as zf:
        for name, body in (reversed(candidates) if reverse else candidates):
            zf.writestr(name, body)
    assert [s.name for s in collect_skills(tmp_path)] == ["a-skill"]


def test_archive_definition_matches_exact_basename_not_suffix_or_noise(tmp_path: Path):
    with zipfile.ZipFile(tmp_path / "decoy.skill", "w") as zf:
        for name in ("NOTSKILL.md", "._SKILL.md", "__MACOSX/SKILL.md"):
            zf.writestr(name, "---\nname: decoy\ndescription: not a definition\n---\n")
        zf.writestr("wrapper/SKILL.md", "---\nname: real-skill\ndescription: real\n---\n")
    assert [s.name for s in collect_skills(tmp_path)] == ["real-skill"]


def test_duplicate_chosen_definition_path_is_ambiguous(tmp_path: Path):
    warnings = []
    with zipfile.ZipFile(tmp_path / "duplicate.skill", "w") as zf:
        zf.writestr("SKILL.md", "---\nname: first\ndescription: first\n---\n")
        with pytest.warns(UserWarning, match="Duplicate name"):
            zf.writestr("SKILL.md", "---\nname: second\ndescription: second\n---\n")
    assert collect_skills(tmp_path, warn=warnings.append) == []
    assert len(warnings) == 1
    assert "ambiguous" in warnings[0]


def test_chosen_wrapped_definition_binds_support_root_despite_other_root_members(tmp_path: Path):
    source = tmp_path / "src"
    source.mkdir()
    with zipfile.ZipFile(source / "mixed.skill", "w") as zf:
        zf.writestr("NOTSKILL.md", "---\nname: decoy\ndescription: not skill\n---\n")
        zf.writestr("unrelated.txt", "not a selected sibling")
        zf.writestr("wrapper/SKILL.md", "---\nname: wrapped\ndescription: selected\n---\n")
        zf.writestr("wrapper/references/guide.txt", "selected sibling")
    output = tmp_path / "out"
    skills = build_marketplace(
        source=source, output=output, marketplace_name="m",
        marketplace_description="d", owner=Owner(name="t"),
    )
    assert [s.name for s in skills] == ["wrapped"]
    plugin = output / "plugins/wrapped/skills/wrapped"
    assert (plugin / "references/guide.txt").read_text() == "selected sibling"
    assert not (plugin / "wrapper").exists()
    assert not (plugin / "unrelated.txt").exists()


@pytest.mark.parametrize("root", ["././SKILL.md", "./SKILL.md"])
def test_archive_depth_uses_normalized_posix_path(tmp_path: Path, root: str):
    source = tmp_path / "src"
    source.mkdir()
    with zipfile.ZipFile(source / "normalized.skill", "w") as zf:
        zf.writestr("z/SKILL.md", "---\nname: nested\ndescription: decoy\n---\n")
        zf.writestr(root, "---\nname: root\ndescription: chosen\n---\n")
        zf.writestr("./references/guide.txt", "selected sibling")
    output = tmp_path / "out"
    skills = build_marketplace(
        source=source, output=output, marketplace_name="m",
        marketplace_description="d", owner=Owner(name="t"),
    )
    assert [s.name for s in skills] == ["root"]
    assert (output / "plugins/root/skills/root/references/guide.txt").read_text() == "selected sibling"


@pytest.mark.parametrize("first,second", [
    ("SKILL.md", "./SKILL.md"),
    ("wrapper/SKILL.md", "wrapper//./SKILL.md"),
])
def test_normalized_duplicate_definition_aliases_are_refused(tmp_path: Path, first: str, second: str):
    warnings = []
    with zipfile.ZipFile(tmp_path / "alias.skill", "w") as zf:
        zf.writestr(first, "---\nname: first\ndescription: first\n---\n")
        zf.writestr(second, "---\nname: second\ndescription: second\n---\n")
    assert collect_skills(tmp_path, warn=warnings.append) == []
    assert len(warnings) == 1
    assert "ambiguous" in warnings[0]
