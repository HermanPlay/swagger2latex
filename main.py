#!/usr/bin/env python3
"""
CLI to convert an OpenAPI 2.0 (Swagger) YAML/JSON file into LaTeX tables.

Features:
 - Render a single endpoint (path + method) into LaTeX tables (operation, parameters, responses)
 - List endpoints
 - Render the entire spec (--all) into LaTeX: all endpoints (grouped by path/method)
 - Optionally include definitions (spec.definitions) as LaTeX tables using tabularx with custom column types
 - Wrap output as a minimal LaTeX document (--as-document)

Usage examples:
  - List available endpoints:
      python3 swagger-latex/main.py --input swagger.yaml --list
  - Generate LaTeX for a specific endpoint:
      python3 swagger-latex/main.py --input swagger.yaml --path /pets/{id} --method GET
  - Generate LaTeX for all endpoints (and include definitions):
      python3 swagger-latex/main.py --input swagger.yaml --all --include-definitions --as-document --title "API Reference"

Notes:
  - YAML input requires PyYAML (pip install pyyaml). JSON input works with stdlib only.
  - This tool supports OpenAPI 2.0 (swagger: "2.0").
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple


def _try_load_yaml(path: str) -> Any:
    ext = os.path.splitext(path)[1].lower()
    if ext in {".json"}:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    # Prefer YAML for .yaml/.yml or unknown extensions
    try:
        import yaml  # type: ignore
    except Exception as e:
        # Best-effort: if file parses as JSON, accept it; otherwise instruct user to install pyyaml
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            raise SystemExit(
                "YAML input requires PyYAML. Install with:\n  pip install pyyaml\n"
                f"While reading: {path}\nOriginal import error: {e}"
            )
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _ensure_openapi2(spec: Dict[str, Any]) -> None:
    if not isinstance(spec, dict) or "swagger" not in spec:
        raise SystemExit("Invalid spec: missing top-level 'swagger' key. This tool supports OpenAPI 2.0 (Swagger).")
    version = str(spec.get("swagger", "")).strip()
    if version != "2.0":
        raise SystemExit(f"Unsupported spec version '{version}'. This tool supports OpenAPI 2.0 (Swagger '2.0').")


def _escape_latex(value: Any) -> str:
    """
    Escape LaTeX special characters in arbitrary text values.

    The set: \\, {, }, _, ^, ~, $, &, #, %
    """
    if value is None:
        return ""
    s = str(value)
    # Replace backslash first to avoid double-escaping
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    # Collapse newlines to spaces for table cells
    s = " ".join(s.splitlines()).strip()
    return s


def _join_csv(items: Optional[Iterable[Any]]) -> str:
    if not items:
        return ""
    return ", ".join(_escape_latex(x) for x in items)


def _method_normalize(method: str) -> str:
    return method.strip().lower()


def _operation_for(spec: Dict[str, Any], path: str, method: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    paths = spec.get("paths", {})
    if path not in paths:
        # Attempt some normalization: ensure path starts with slash
        alt = path if path.startswith("/") else f"/{path}"
        if alt in paths:
            path = alt
        else:
            available = ", ".join(sorted(paths.keys()))
            raise SystemExit(f"Path '{path}' not found. Available paths:\n{available}")
    node = paths[path]
    method_l = _method_normalize(method)
    if method_l not in node:
        available_methods = ", ".join(sorted(k.upper() for k in node.keys() if not k.startswith("x-") and k != "parameters"))
        raise SystemExit(f"Method '{method.upper()}' not found under path '{path}'. Available methods: {available_methods}")
    return node[method_l], node  # (operation, path_node)


def _merge_parameters(path_params: List[Dict[str, Any]] | None, op_params: List[Dict[str, Any]] | None) -> List[Dict[str, Any]]:
    """
    Merge path-level and operation-level parameters.
    Operation-level overrides duplicates where (name, in) matches.
    """
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for p in (path_params or []):
        key = (p.get("name", ""), p.get("in", ""))
        merged[key] = p
    for p in (op_params or []):
        key = (p.get("name", ""), p.get("in", ""))
        merged[key] = p
    return list(merged.values())


def _schema_to_str(schema: Dict[str, Any] | None) -> str:
    if not schema:
        return ""
    if "$ref" in schema:
        ref = str(schema["$ref"])
        # Show the last component of the ref for readability
        short = ref.split("/")[-1] if "/" in ref else ref
        # Strip ApiResponse-/api-response- prefix if present
        short_lower = short.lower()
        if short_lower.startswith(("apiresponse-", "api-response-", "paginatedresult-", "paginated-result-")):
            short = short.split("-", 1)[-1] if "-" in short else short
        base_type = short.split('-')[-1].split('_')[-1]
        if base_type in ('string', 'int64'):
           return _escape_latex(short)
        return f"{_escape_latex(short)} (\\ref{{tab:{_safe_label(base_type)}}})"
    typ = schema.get("type")
    fmt = schema.get("format")
    if typ == "array":
        items = schema.get("items", {})
        return f"array of {_schema_to_str(items)}"
    if typ == "object":
        # Try to show properties summary
        props = schema.get("properties", {})
        if props:
            names = ", ".join(_escape_latex(k) for k in props.keys())
            return f"object {{{names}}}"
        return "object"
    if typ:
        if fmt:
            return f"{_escape_latex(typ)} ({_escape_latex(fmt)})"
        return _escape_latex(typ)
    ref = schema.get("allOf")
    if ref:
        ref = ref[0].get("$ref", "")
        short = ref.split("/")[-1] if "/" in ref else ref
        # Strip ApiResponse-/api-response- prefix if present
        short_lower = short.lower()
        if short_lower.startswith(("apiresponse-", "paginatedresult-", )):
            short = short.split("-", 1)[-1] if "-" in short else short
        return f"{_escape_latex(short)} (\\ref{{tab:{_safe_label(short.split('-')[-1])}}})"
    # Fallback
    return _escape_latex(json.dumps(schema, ensure_ascii=False))


def _parameter_type_str(p: Dict[str, Any]) -> Tuple[str, str]:
    """
    Returns (type, format_or_items)
    """
    if "schema" in p:
        return (_schema_to_str(p["schema"]), "")
    typ = p.get("type", "")
    fmt = p.get("format", "")
    if typ == "array":
        items = p.get("items", {})
        item_s = _schema_to_str(items) if isinstance(items, dict) else _escape_latex(str(items))
        return ("array", f"items={item_s}")
    return (_escape_latex(typ), _escape_latex(fmt))


def _security_to_str(op: Dict[str, Any]) -> str:
    sec = op.get("security")
    if not sec:
        return ""
    parts = []
    for requirement in sec:
        for name, scopes in requirement.items():
            if scopes:
                parts.append(f"{name} ({', '.join(scopes)})")
            else:
                parts.append(str(name))
    return _join_csv(parts)


def _headers_to_str(headers: Dict[str, Any] | None) -> str:
    if not headers:
        return ""
    bits: List[str] = []
    for k, v in headers.items():
        typ = v.get("type", "")
        desc = v.get("description", "")
        fmt = v.get("format")
        piece = f"{k}: {typ}" + (f" ({fmt})" if fmt else "")
        if desc:
            piece += f" – {desc}"
        bits.append(piece)
    return _join_csv(bits)


def _examples_to_str(examples: Dict[str, Any] | None) -> str:
    if not examples:
        return ""
    # Only show available content-types, to avoid dumping large JSON values into tables
    types = ", ".join(examples.keys())
    return f"examples for: {types}"


def _render_operation_table(spec: Dict[str, Any], op: Dict[str, Any], path: str, method: str, escape: bool) -> str:
    # Resolve effective consumes/produces: operation > path > root
    def _eff_list(key: str) -> List[str]:
        return (op.get(key)
                or spec.get("paths", {}).get(path, {}).get(key)
                or spec.get(key)
                or []) or []

    consumes = _eff_list("consumes")
    produces = _eff_list("produces")

    rows: List[Tuple[str, str]] = [
        ("Tags", _join_csv(op.get("tags", []))),
        ("Consumes", _join_csv(consumes)),
        ("Produces", _join_csv(produces)),
    ]
    if not escape:
        # If user asked not to escape, still ensure strings but skip escaping
        def _id(x: Any) -> str: return "" if x is None else str(x)
        rows = [(k, _id(v)) for k, v in rows]
    else:
        rows = [(k, _escape_latex(v)) for k, v in rows]

    lines: List[str] = []
    lines.append(op.get("description", ""))
    lines.append(r"\begin{table}[H]")
    lines.append(r"\centering")
    lines.append(r"\begin{tabularx}{\textwidth}{|L|X|}")
    lines.append(r"\hline")
    for k, v in rows:
        lines.append(fr"{k} & {v} \\\hline")
    lines.append(r"\end{tabularx}")
    caption = f"Endpoint details"
    lines.append(rf"\caption{{{caption}}}")
    lines.append(r"\end{table}")
    return "\n".join(lines)


def _render_parameters_table(spec: Dict[str, Any], op: Dict[str, Any], path_node: Dict[str, Any], escape: bool) -> str:
    # Merge path-level and operation-level parameters
    params = _merge_parameters(path_node.get("parameters"), op.get("parameters"))
    lines: List[str] = []
    if not params:
        return ""

    lines.append(r"\begin{table}[H]")
    lines.append(r"\centering")
    lines.append(r"\begin{tabularx}{\textwidth}{|X|X|l|X|X|}")
    lines.append(r"\hline")
    lines.append(r"Name & In & Required & Type & Description \\")
    lines.append(r"\hline")

    # collect inline object schemas to render as separate tabularx tables after the parameters table
    inline_schemas: List[Tuple[str, Dict[str, Any]]] = []

    for p in params:
        name = p.get("name", "")
        in_ = p.get("in", "")
        req = "true" if p.get("required", False) else "false"
        typ, fmt = _parameter_type_str(p)
        desc = p.get("description", "")
        if not escape:
            row = (str(name), str(in_), req, str(typ), str(desc))
        else:
            row = (_escape_latex(name), _escape_latex(in_), req, typ, _escape_latex(desc))
        lines.append(" {} & {} & {} & {} & {} \\\\ \\hline".format(*row))

        # capture inline object schema (e.g., body parameter with schema: { type: object, properties: {...} })
        if "schema" in p and isinstance(p.get("schema"), dict):
            sch = p["schema"]
            if sch.get("type") == "object" and sch.get("properties"):
                inline_schemas.append((name, sch))

    lines.append(r"\end{tabularx}")
    caption = f"Input parameters"
    lines.append(rf"\caption{{{caption}}}")
    lines.append(r"\end{table}")

    # Render inline schemas (as requested, objects are represented using tabularx L/T/X tables)
    if inline_schemas:
        lines.append("")  # blank line
        for pname, pschema in inline_schemas:
            caption = f"Schema for parameter {pname}."
            label = f"tab:param-{_safe_label(pname)}"
            if escape:
                caption_txt = _escape_latex(caption)
                pname_render = _escape_latex(pname)
            else:
                caption_txt = caption
                pname_render = pname
            lines.append(r"\begin{table}[H]")
            lines.append(r"\centering")
            lines.append(r"\begin{tabularx}{\textwidth}{|L|T|X|}")
            lines.append(r"\hline")
            lines.append(r"\textbf{Field} & \textbf{Type} & \textbf{Description} \\ \hline")
            props = pschema.get("properties", {}) or {}
            if not props:
                lines.append(r"\multicolumn{3}{|c|}{No properties} \\ \hline")
            else:
                for prop_name in sorted(props.keys()):
                    prop = props[prop_name] or {}
                    field_cell = r"\texttt{" + (_escape_latex(prop_name) if escape else prop_name) + r"}"
                    t = _schema_to_str(prop)
                    d = prop.get("description", "") or ""
                    if escape:
                        t_cell = _escape_latex(t)
                        d_cell = _escape_latex(d)
                    else:
                        t_cell = t
                        d_cell = d
                    lines.append(f"{field_cell} & {t_cell} & {d_cell} \\\\ \\hline")
            lines.append(r"\end{tabularx}")
            lines.append(r"\caption{" + caption_txt + r"}")
            lines.append(r"\label{" + label + r"}")
            lines.append(r"\end{table}")
            lines.append("")

    return "\n".join(lines)


def _render_responses_table(op: Dict[str, Any], escape: bool) -> str:
    responses = op.get("responses", {}) or {}
    lines: List[str] = []
    lines.append(r"\begin{table}[H]")
    lines.append(r"\begin{tabularx}{\textwidth}{|T|L|X|}")
    lines.append(r"\hline")
    lines.append(r"Status & Description & Schema/Headers \\")
    lines.append(r"\hline")

    if not responses:
        return ""
    else:
        for code, rdef in responses.items():
            desc = rdef.get("description", "")
            schema_obj = rdef.get("schema")
            schema = _schema_to_str(schema_obj)

            row = (_escape_latex(code), _escape_latex(desc), schema)
            lines.append(f"{row[0]} & {row[1]} & {row[2]} \\\\ \\hline")

    lines.append(r"\end{tabularx}")
    lines.append(r"\caption{Response details}")
    lines.append(r"\end{table}")

    return "\n".join(lines)


def _list_endpoints(spec: Dict[str, Any], path_filter: Optional[str] = None) -> str:
    paths = spec.get("paths", {}) or {}
    lines: List[str] = []
    sorted_paths = sorted(paths.keys())
    for p in sorted_paths:
        if path_filter and p != path_filter and (("/" + path_filter.lstrip("/")) != p):
            continue
        node = paths[p]
        methods = [m for m in node.keys() if m.lower() in {"get", "post", "put", "patch", "delete", "options", "head"}]
        methods_sorted = sorted(methods, key=lambda x: x.lower())
        for m in methods_sorted:
            op = node.get(m, {}) or {}
            opid = op.get("operationId", "")
            summary = op.get("summary", "")
            lines.append(f"{m.upper():7} {p}  {('- ' + opid) if opid else ''}  {('- ' + summary) if summary else ''}")
    if not lines:
        return "No endpoints found."
    return "\n".join(lines)


def _safe_label(name: str) -> str:
    """Create a LaTeX-safe label fragment from an arbitrary name."""
    s = name.lower()
    # replace non-alphanum with dash
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = s.strip("-")
    if not s:
        s = "definition"
    return s


def _render_definitions_table(defs: Dict[str, Any] | None, escape: bool) -> str:
    """
    Render each definition as a full tabularx table with columns |L|T|X|.

    Column mapping:
      - L: Field (monospaced, ragged-right)
      - T: Type (centered)
      - X: Description (flexible width)
    """
    if not defs:
        return "% No definitions in spec\n"
    parts: List[str] = []
    for name in sorted(defs.keys()):
        # Skip ApiResponse-* proxy definitions
        nlow = name.lower()
        if nlow.startswith(("apiresponse-",  "paginatedresult-", )):
            continue
        schema = defs.get(name) or {}
        label = f"tab:{_safe_label(name)}"
        parts.append(r"\begin{table}[H]")
        parts.append(r"\centering")
        parts.append(r"\begin{tabularx}{\textwidth}{|X|X|X|}")
        parts.append(r"\hline")
        parts.append(r"\textbf{Field} & \textbf{Type} & \textbf{Description} \\ \hline")
        props = schema.get("properties", {}) or {}
        enum = schema.get("enum", [])
        if not props:
            if not enum:
                parts.append(r"\multicolumn{3}{|c|}{No properties} \\ \hline")
                caption = f"{name} Object."
            else:
                enum_vals = ", ".join(_escape_latex(str(v)) for v in enum)
                parts.append(r"\multicolumn{3}{|c|}{Enum values: " + enum_vals + r"} \\ \hline")
                caption = f"{name} Enum."
        else:
            caption = f"{name} structure."
            for prop_name in sorted(props.keys()):
                p = props[prop_name] or {}
                # field name as monospaced text
                field_cell = r"\texttt{" + (_escape_latex(prop_name) if escape else prop_name) + r"}"
                # type string
                t = _schema_to_str(p)
                # description
                d = p.get("description", "") or ""
                t_cell = t
                d_cell = _escape_latex(d)
                parts.append(f"{field_cell} & {t_cell} & {d_cell} \\\\ \\hline")
        parts.append(r"\end{tabularx}")

        caption_escaped = _escape_latex(caption)
        parts.append(r"\caption{" + caption_escaped + r"}")
        parts.append(r"\label{" + label + r"}")
        parts.append(r"\end{table}")
        parts.append("")  # blank line between tables
    return "\n".join(parts)


def generate_for_endpoint(
    spec: Dict[str, Any],
    path: str,
    method: str,
    escape_latex: bool = True,
    section_title: Optional[str] = None,
) -> str:
    op, path_node = _operation_for(spec, path, method)

    parts: List[str] = []
    title = section_title or f"{method.upper()} {path}"
    parts.append(r"\subsection*{" + (_escape_latex(title) if escape_latex else title) + r"}")
    parts.append("")
    parts.append("% Operation metadata")
    parts.append(_render_operation_table(spec, op, path, method, escape_latex))
    parts.append("")
    parts.append("% Parameters")
    parts.append(_render_parameters_table(spec, op, path_node, escape_latex))
    parts.append("")
    parts.append("% Responses")
    parts.append(_render_responses_table(op, escape_latex))
    parts.append("")

    # Also include request/response examples of inline schemas if present (handled inside the rendering functions).
    # Keep a small separation for readability when this fragment is included into a larger document.
    parts.append(r"% --- End of endpoint ---")
    parts.append("")

    return "\n".join(parts)


def generate_for_all(
    spec: Dict[str, Any],
    escape_latex: bool = True,
    include_definitions: bool = True,
) -> str:
    """
    Render the entire spec: iterate over all paths and methods and render each endpoint.
    Optionally render definitions as tabularx tables using the L/T/X layout.
    """
    parts: List[str] = []
    parts.append(r"\section*{API Endpoints}")
    parts.append("")
    paths = spec.get("paths", {}) or {}
    # Sort to make output deterministic
    for path in sorted(paths.keys()):
        node = paths[path] or {}
        methods = [m for m in node.keys() if m.lower() in {"get", "post", "put", "patch", "delete", "options", "head"}]
        for method in sorted(methods, key=lambda x: x.lower()):
            try:
                parts.append(generate_for_endpoint(spec, path, method, escape_latex=escape_latex))
            except SystemExit as e:
                # Include a note in the document rather than stopping
                msg = f"Failed to render {method.upper()} {path}: {e}"
                parts.append(r"\textbf{Error:} " + (_escape_latex(msg) if escape_latex else msg))
                parts.append("")
    if include_definitions:
        parts.append(r"\section*{Definitions}")
        parts.append("")
        parts.append(_render_definitions_table(spec.get("definitions"), escape_latex))
    return "\n".join(parts)


def _wrap_as_document(body: str, title: Optional[str]) -> str:
    title = title or "API Reference"
    # Add required packages and define column types for tabularx
    preamble_lines = [
        r"\documentclass{article}",
        r"\usepackage[margin=1in]{geometry}",
        r"\usepackage[T1]{fontenc}",
        r"\usepackage{lmodern}",
        r"\usepackage{array}",
        r"\usepackage{tabularx}",
        r"\usepackage{float}",         # for [H]
        r"\usepackage{caption}",
        r"\usepackage{longtable}",
        r"\usepackage{hyperref}",
        r"\usepackage{ragged2e}",      # for ragged-right control inside X
        # Define custom column types:
        #   L - monospaced ragged-right X column
        #   T - centered X column
        r"\newcolumntype{L}{>{\ttfamily\raggedright\arraybackslash}X}",
        r"\newcolumntype{T}{>{\centering\arraybackslash}X}",
        # X is provided by tabularx already
    ]
    return "\n".join(
        preamble_lines
        + [
            r"\title{" + _escape_latex(title) + r"}",
            r"\date{}",
            r"\begin{document}",
            r"\maketitle",
            body,
            r"\end{document}",
        ]
    )


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Convert OpenAPI 2.0 (Swagger) YAML/JSON to LaTeX tables.")
    p.add_argument("-i", "--input", required=True, help="Path to swagger.yaml or swagger.json (OpenAPI 2.0).")
    p.add_argument("-p", "--path", help="Endpoint path, e.g. /pets/{id}. Use --list to see available paths.")
    p.add_argument("-m", "--method", help="HTTP method for the endpoint, e.g. GET, POST, PUT, DELETE.")
    p.add_argument("-o", "--output", help="Write output to a file instead of stdout.")
    p.add_argument("-l", "--list", action="store_true", help="List available endpoints, optionally filter by --path.")
    p.add_argument("--all", action="store_true", help="Render the entire spec (all endpoints).")
    p.add_argument("--include-definitions", action="store_true", help="When used with --all, include definitions section.")
    p.add_argument("--as-document", action="store_true", help="Wrap output in a minimal LaTeX document.")
    p.add_argument("--title", help="Title for the LaTeX document or section.")
    p.add_argument("--no-escape", action="store_true", help="Do not escape LaTeX in values from the spec (use with caution).")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    args = _parse_args(argv)
    spec = _try_load_yaml(args.input)
    _ensure_openapi2(spec)

    if args.list:
        listing = _list_endpoints(spec, path_filter=args.path)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(listing + "\n")
        else:
            print(listing)
        return

    if args.all:
        body = generate_for_all(spec, escape_latex=not args.no_escape, include_definitions=args.include_definitions)
        if args.as_document:
            title = args.title or "API Reference"
            final = _wrap_as_document(body, title=title)
        else:
            header = "% LaTeX tables for full spec generated by swagger-latex\n" \
                     "% Recommended packages in your preamble:\n" \
                     "%   \\usepackage[T1]{fontenc}\n" \
                     "%   \\usepackage{lmodern}\n" \
                     "%   \\usepackage{array}\n" \
                     "%   \\usepackage{tabularx}\n" \
                     "%   \\usepackage{float}\n"
            final = header + "\n" + body
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(final + "\n")
        else:
            print(final)
        return

    # Single-endpoint mode (existing behavior)
    if not args.path or not args.method:
        raise SystemExit("Please provide both --path and --method, or use --list or --all to process the whole spec.")

    body = generate_for_endpoint(
        spec=spec,
        path=args.path,
        method=args.method,
        escape_latex=not args.no_escape,
        section_title=args.title if not args.as_document else None,
    )

    if args.as_document:
        title = args.title or f"{args.method.upper()} {args.path}"
        final = _wrap_as_document(body, title=title)
    else:
        # Add a short comment header indicating recommended packages if user pastes into their document
        header = "% LaTeX tables for endpoint generated by swagger-latex\n" \
                 "% Recommended packages in your preamble:\n" \
                 "%   \\usepackage[T1]{fontenc}\n" \
                 "%   \\usepackage{lmodern}\n" \
                 "%   \\usepackage{array}\n" \
                 "%   \\usepackage{tabularx}\n"
        final = header + "\n" + body

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(final + "\n")
    else:
        print(final)


if __name__ == "__main__":
    main()
