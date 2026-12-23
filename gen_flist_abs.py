#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Generate absolute-path HDL filelists for VCS and Vivado.

Python 3.7+

Features:
  - Recursive -f and -f<file> expansion
  - Resolve paths relative to the base directory
  - Convert HDL source paths to absolute paths
  - Support -v <file>
  - Support -y <directory>
  - Support +incdir+dir1+dir2
  - Preserve +define+ and other options
  - Support multiple tokens on one line
  - Preserve full-line comments, inline comments and blank lines
  - Preserve duplicate HDL entries
  - Detect circular filelist includes
  - Optionally copy all referenced source files into one zip,
    preserving directory hierarchy
"""

import argparse
import os
import re
import shlex
import sys
import zipfile
from pathlib import Path


HDL_EXTENSIONS = (
    ".v",
    ".sv",
    ".vh",
    ".svh",
    ".vp",
    ".vhd",
    ".vhdl",
    ".va",
    ".vams",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".lib",
    ".lib.src",
    ".lib.srcp",
)


def absolute_path(path_text, base_dir):
    """Resolve path relative to base_dir; allow nonexistent paths."""
    path = Path(path_text)

    if not path.is_absolute():
        path = Path(base_dir) / path

    return str(path.resolve(strict=False))


def is_hdl_file(token):
    """Check whether a token has a recognized HDL/source extension."""
    lower = token.lower()
    return any(lower.endswith(ext) for ext in HDL_EXTENSIONS)


def split_comment(line):
    """
    Split code and comment.

    Recognizes:
      // comment
      # comment

    Comment markers inside quoted strings are ignored.
    """
    quote = None
    escaped = False

    for i, ch in enumerate(line):
        if escaped:
            escaped = False
            continue

        if quote:
            if ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue

        if ch in ("'", '"'):
            quote = ch
            continue

        if line.startswith("//", i):
            return line[:i], line[i:]

        if ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i], line[i:]

    return line, ""


def tokenize(code, filelist_path, line_number):
    """Split a filelist line using shell-like quoting."""
    try:
        return shlex.split(code, comments=False, posix=True)
    except ValueError as exc:
        raise RuntimeError(
            "{}:{}: token parsing error: {}".format(
                filelist_path, line_number, exc
            )
        )


def quote_token(token):
    """Quote tokens containing whitespace or shell-special characters."""
    if token == "":
        return '""'

    if re.search(r'\s|["\']', token):
        return '"' + token.replace("\\", "\\\\").replace('"', '\\"') + '"'

    return token


class FilelistGenerator:

    def __init__(self, base_dir=None):
        self.base_dir = Path(
            base_dir if base_dir else os.getcwd()
        ).resolve(strict=False)

        # Active recursion stack: used only for cycle detection.
        # Do NOT globally skip a filelist, because duplicate expansion
        # is intentional in preserve mode.
        self.active_filelists = []

        self.output_lines = []

        # Unique absolute source paths referenced by the filelist, in order.
        # A dict is used as an ordered set.
        self.source_files = {}

    def emit(self, line):
        self.output_lines.append(line)

    def resolve_path(self, token, current_dir):
        return absolute_path(token, current_dir)

    def process_incdir(self, token, current_dir):
        """
        Convert:
          +incdir+../include
          +incdir+../inc1+../inc2

        Keep the +incdir+ prefix.
        """
        prefix = "+incdir+"
        dirs_text = token[len(prefix):]

        if not dirs_text:
            return token

        dirs = dirs_text.split("+")
        abs_dirs = []

        for directory in dirs:
            if directory:
                abs_dirs.append(
                    self.resolve_path(directory, current_dir)
                )

        if not abs_dirs:
            return token

        return prefix + "+".join(abs_dirs)

    def process_tokens(self, tokens, current_dir,
                       filelist_path, line_number):
        """
        Process tokens in order.

        Returns a list of events. Each include event is expanded
        at its original position.
        """
        events = []
        i = 0

        while i < len(tokens):
            token = tokens[i]

            # ---------------------------------------------
            # -f child.f
            # ---------------------------------------------
            if token == "-f":
                if i + 1 >= len(tokens):
                    raise RuntimeError(
                        "{}:{}: '-f' requires a filelist path".format(
                            filelist_path, line_number
                        )
                    )

                child = tokens[i + 1]
                child_abs = self.resolve_path(child, current_dir)

                events.append(("include", child_abs))
                i += 2
                continue

            # ---------------------------------------------
            # -fchild.f
            # ---------------------------------------------
            if token.startswith("-f") and token != "-f":
                child = token[2:]

                if not child:
                    raise RuntimeError(
                        "{}:{}: invalid -f option".format(
                            filelist_path, line_number
                        )
                    )

                child_abs = self.resolve_path(child, current_dir)
                events.append(("include", child_abs))
                i += 1
                continue

            # ---------------------------------------------
            # -v source_file
            # ---------------------------------------------
            if token == "-v":
                if i + 1 >= len(tokens):
                    raise RuntimeError(
                        "{}:{}: '-v' requires a file path".format(
                            filelist_path, line_number
                        )
                    )

                source = tokens[i + 1]
                abs_source = self.resolve_path(source, current_dir)
                self.source_files[abs_source] = None

                events.append(("token", "-v"))
                events.append(("token", abs_source))

                i += 2
                continue

            # ---------------------------------------------
            # -y library_directory
            # ---------------------------------------------
            if token == "-y":
                if i + 1 >= len(tokens):
                    raise RuntimeError(
                        "{}:{}: '-y' requires a directory".format(
                            filelist_path, line_number
                        )
                    )

                directory = tokens[i + 1]
                abs_directory = self.resolve_path(
                    directory, current_dir
                )

                events.append(("token", "-y"))
                events.append(("token", abs_directory))

                i += 2
                continue

            # ---------------------------------------------
            # +incdir+dir1+dir2
            # ---------------------------------------------
            if token.startswith("+incdir+"):
                events.append((
                    "token",
                    self.process_incdir(token, current_dir)
                ))
                i += 1
                continue

            # ---------------------------------------------
            # Preserve defines and simulator options.
            # ---------------------------------------------
            if token.startswith("+") or token.startswith("-"):
                events.append(("token", token))
                i += 1
                continue

            # ---------------------------------------------
            # HDL source file
            # ---------------------------------------------
            if is_hdl_file(token):
                abs_path = self.resolve_path(token, current_dir)
                self.source_files[abs_path] = None
                events.append(("token", abs_path))
                i += 1
                continue

            # Unknown token: preserve unchanged.
            events.append(("token", token))
            i += 1

        return events

    def process_filelist(self, filelist_path):
        """Read and recursively expand one filelist."""
        filelist = Path(filelist_path).resolve(strict=False)

        if not filelist.exists():
            raise RuntimeError(
                "Filelist not found: {}".format(filelist)
            )

        if not filelist.is_file():
            raise RuntimeError(
                "Not a file: {}".format(filelist)
            )

        filelist_str = str(filelist)

        # Detect cycle in the current recursion chain.
        if filelist_str in self.active_filelists:
            cycle = self.active_filelists + [filelist_str]

            raise RuntimeError(
                "Circular -f include detected:\n  {}".format(
                    "\n  -> ".join(cycle)
                )
            )

        self.active_filelists.append(filelist_str)

        # All relative paths in all filelists use the same base directory.
        current_dir = self.base_dir
        # current_dir = filelist.parent

        try:
            with filelist.open(
                "r", encoding="utf-8", errors="replace"
            ) as fp:

                for line_number, raw_line in enumerate(fp, 1):
                    line = raw_line.rstrip("\r\n")

                    # Preserve blank lines.
                    if not line.strip():
                        self.emit("")
                        continue

                    stripped = line.lstrip()

                    # Preserve full-line comments.
                    if stripped.startswith("//") or stripped.startswith("#"):
                        self.emit(line)
                        continue

                    code, comment = split_comment(line)

                    # Comment-only line.
                    if not code.strip():
                        self.emit(line)
                        continue

                    tokens = tokenize(
                        code,
                        filelist_str,
                        line_number
                    )

                    if not tokens:
                        self.emit(line)
                        continue

                    events = self.process_tokens(
                        tokens,
                        current_dir,
                        filelist_str,
                        line_number
                    )

                    # Buffer regular tokens until an include is found.
                    pending_tokens = []

                    def flush_tokens():
                        if pending_tokens:
                            self.emit(
                                " ".join(
                                    quote_token(t)
                                    for t in pending_tokens
                                )
                            )
                            pending_tokens[:] = []

                    for event_type, value in events:
                        if event_type == "token":
                            pending_tokens.append(value)
                        elif event_type == "include":
                            flush_tokens()
                            self.process_filelist(value)

                    flush_tokens()

                    # Preserve inline comment on the final output line.
                    # If the line contained only an include, emit comment
                    # as a separate line rather than attaching it to child.
                    if comment:
                        if pending_tokens:
                            pass
                        else:
                            self.emit(comment)

        finally:
            self.active_filelists.pop()

    def generate(self, input_filelists):
        for filelist in input_filelists:
            top = Path(filelist)

            if not top.is_absolute():
                top = self.base_dir / top

            self.process_filelist(top)

        return self.output_lines


def archive_name(path, root=None):
    """
    Return the path stored inside the zip.

    If root is given and path lies under it, the name is relative to root.
    Otherwise the full absolute path is kept, minus its drive/root anchor,
    so the directory hierarchy is preserved either way.
    """
    path = Path(path)

    if root is not None:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            pass  # Outside root: fall back to the full path below.

    return path.relative_to(path.anchor).as_posix()


def build_zip(files, zip_path, root=None):
    """
    Copy files into a single zip, preserving directory hierarchy.

    Returns (zip_path, added, missing).
    """
    zip_path = Path(zip_path).resolve(strict=False)
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    added = []
    missing = []
    seen_names = set()

    with zipfile.ZipFile(
        zip_path, "w", compression=zipfile.ZIP_DEFLATED
    ) as zf:
        for src in files:
            src_path = Path(src)

            if not src_path.is_file():
                missing.append(str(src_path))
                print("WARNING: source not found, skipped: {}".format(
                    src_path), file=sys.stderr)
                continue

            name = archive_name(src_path, root)

            # Two different sources can map to the same name when the
            # root is narrower than expected; keep the first and warn.
            if name in seen_names:
                print("WARNING: duplicate archive name, skipped: {}".format(
                    name), file=sys.stderr)
                continue

            seen_names.add(name)
            zf.write(src_path, arcname=name)
            added.append(name)

    return zip_path, added, missing


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Generate absolute HDL filelists for VCS and Vivado"
        )
    )

    parser.add_argument(
        "filelists",
        nargs="+",
        help="Input filelists"
    )

    parser.add_argument(
        "-b",
        "--base",
        default=os.getcwd(),
        help="Base directory for relative top-level filelists"
    )

    parser.add_argument(
        "-o",
        "--output",
        default="filelist_abs.f",
        help="Output filelist path"
    )

    parser.add_argument(
        "-z",
        "--zip",
        default=None,
        help="Also copy all referenced source files into this zip, "
             "preserving directory hierarchy"
    )

    parser.add_argument(
        "--zip-root",
        default=None,
        help="Store zip entries relative to this directory "
             "(default: full absolute path without drive/root)"
    )

    args = parser.parse_args()

    generator = FilelistGenerator(base_dir=args.base)

    try:
        lines = generator.generate(args.filelists)

        output_path = Path(args.output).resolve(strict=False)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with output_path.open(
            "w", encoding="utf-8", newline="\n"
        ) as fp:
            for line in lines:
                fp.write(line + "\n")

        print("Generated   : {}".format(output_path))
        print("Output lines: {}".format(len(lines)))

        if args.zip:
            zip_root = (
                Path(args.zip_root).resolve(strict=False)
                if args.zip_root else None
            )
            zip_path, added, missing = build_zip(
                generator.source_files.keys(), args.zip, zip_root
            )
            print("Zip         : {}".format(zip_path))
            print("Zipped files: {}".format(len(added)))
            if missing:
                print("Missing     : {}".format(len(missing)))

    except Exception as exc:
        print("ERROR: {}".format(exc), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
