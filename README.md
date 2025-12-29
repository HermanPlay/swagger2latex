# swagger-latex

Convert a Swagger (OpenAPI 2.0) spec in YAML/JSON into readable LaTeX tables for a single endpoint (path + method).

This is useful when you want to include endpoint documentation in a PDF or any LaTeX-based document.

## Requirements

- Python 3.12+
- For YAML input: PyYAML
  - Install with: `pip install pyyaml`

JSON input is supported with the Python standard library only.

## Quick start

From the project root:

- List all endpoints in your Swagger file:
  ```
  python3 swagger-latex/main.py --input path/to/swagger.yaml --list
  ```

- List endpoints filtered by a path:
  ```
  python3 swagger-latex/main.py -i path/to/swagger.yaml --list --path /pets
  ```

- Generate LaTeX tables for a specific endpoint:
  ```
  python3 swagger-latex/main.py -i path/to/swagger.yaml -p /pets/{id} -m GET
  ```

- Write the output to a file:
  ```
  python3 swagger-latex/main.py -i swagger.yaml -p /pets/{id} -m GET -o endpoint.tex
  ```

- Wrap the result as a minimal, standalone LaTeX document:
  ```
  python3 swagger-latex/main.py -i swagger.yaml -p /pets/{id} -m GET --as-document --title "GET /pets/{id}" -o endpoint.tex
  ```

- If your values already contain LaTeX and you prefer no escaping (use with caution):
  ```
  python3 swagger-latex/main.py -i swagger.yaml -p /pets/{id} -m GET --no-escape
  ```

## What the output looks like

The CLI generates three LaTeX tables:
- Operation metadata (method, path, summary, tags, consumes/produces, etc.)
- Parameters (name, in, required, type, format/items, description)
- Responses (status, description, schema/headers summary)

You can paste these tables directly into your LaTeX document, or use `--as-document` for a ready-to-compile `.tex` file.

Below is a complete example using a minimal Swagger (OpenAPI 2.0) snippet and the corresponding LaTeX output.

### Example Swagger (OpenAPI 2.0)

```
swagger: "2.0"
info:
  title: Pet API
  version: "1.0.0"
schemes:
  - https
produces:
  - application/json
paths:
  /pets/{id}:
    get:
      summary: Get a single pet
      description: Returns a pet by its ID.
      operationId: getPetById
      tags: [Pets]
      parameters:
        - name: id
          in: path
          required: true
          type: integer
          format: int64
          description: ID of the pet
        - name: include
          in: query
          required: false
          type: array
          items:
            type: string
          description: Optional fields to include in the response
        - name: X-Request-ID
          in: header
          required: false
          type: string
          format: uuid
          description: Correlation ID for the request
      responses:
        "200":
          description: Successful response
          schema:
            $ref: "#/definitions/Pet"
          headers:
            X-Rate-Limit-Remaining:
              type: integer
              description: Remaining requests in the current window
          examples:
            application/json:
              id: 123
              name: "Rex"
        "404":
          description: Pet not found
        default:
          description: Unexpected error
          schema:
            $ref: "#/definitions/Error"
definitions:
  Pet:
    type: object
    properties:
      id:
        type: integer
        format: int64
      name:
        type: string
  Error:
    type: object
    properties:
      code:
        type: integer
      message:
        type: string
```

### Generated LaTeX (tables for GET /pets/{id})

Note: You may want these packages in your LaTeX preamble:
```
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{array}
```

```
\section*{GET /pets/\{id\}}

% Operation metadata
\begin{tabular}{ll}
\hline
Method & GET \\
Path & /pets/\{id\} \\
Summary & Get a single pet \\
Description & Returns a pet by its ID. \\
OperationId & getPetById \\
Tags & Pets \\
Consumes &  \\
Produces & application/json \\
Schemes & https \\
Deprecated & False \\
Security &  \\
\hline
\end{tabular}

% Parameters
\begin{tabular}{llllll}
\hline
Name & In & Required & Type & Format/Items & Description \\
\hline
 id & path & true & integer & int64 & ID of the pet \\
 include & query & false & array & items=string & Optional fields to include in the response \\
 X-Request-ID & header & false & string & uuid & Correlation ID for the request \\
\hline
\end{tabular}

% Responses
\begin{tabular}{lll}
\hline
Status & Description & Schema/Headers \\
\hline
200 & Successful response & Pet (ref: \#\//definitions/Pet) ; X-Rate-Limit-Remaining: integer – Remaining requests in the current window ; examples for: application/json \\
404 & Pet not found &  \\
default & Unexpected error & Error (ref: \#\//definitions/Error) \\
\hline
\end{tabular}
```

If you run with `--as-document --title "GET /pets/{id}"`, the CLI will wrap the above tables in a minimal LaTeX document, ready to `pdflatex`.

## Tips

- If you see an error about missing `PyYAML`, install it with:
  ```
  pip install pyyaml
  ```
- The tool supports JSON input without any extra dependencies:
  ```
  python3 swagger-latex/main.py -i swagger.json -p /pets/{id} -m GET
  ```
- The tool focuses on OpenAPI 2.0. If your spec is 3.x, consider converting to 2.0 or extending the script.

## Caveats

- `$ref` schemas are summarized by name (e.g., `Pet`) and include the ref path; definitions are not expanded inline.
- Response examples are summarized by content types only to keep tables compact.
- Complex schema constraints (e.g., `minimum`, `enum`, `allOf`) are not fully represented in the table format.
- Only a single endpoint is rendered per invocation; use multiple invocations to generate multiple sections.

## License

MIT