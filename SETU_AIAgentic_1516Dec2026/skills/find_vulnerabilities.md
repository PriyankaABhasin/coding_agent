# Skill: finding vulnerabilities in Python code

Work through these classes for every function. For each one, ask the question,
find the exact line where the answer is "yes", and report that line.

## 1. Injection (untrusted data reaches an interpreter)
- **SQL**: a query built with `+`, f-strings, `%` or `.format()` from request data. Fix: parameterized queries. -> `sql_injection`
- **Command**: `os.system`, `subprocess(..., shell=True)`, `eval`, `exec` with outside data. -> `command_injection`
- **Path**: user input inside `open()`, `send_file`, `os.path.join` with no check that the result stays inside the intended folder (`../`). -> `path_traversal`
- **XSS**: user data written into HTML without escaping, `render_template_string` with user text, `|safe`. -> `xss`
- **SSRF**: the server fetches a URL the user chose (`requests.get(url)`) with no allow-list. -> `ssrf`

## 2. Input handling
- Trusting types, lengths and ranges from the client; missing validation before use.
- Deserializing untrusted bytes: `pickle.loads`, `yaml.load` without SafeLoader, `marshal`. -> `insecure_deserialization`

## 3. Secrets and cryptography
- Passwords, API keys or tokens written in source, defaults like `SECRET_KEY = "changeme"`. -> `hardcoded_secret`
- MD5/SHA1 for passwords, `random` for tokens, ECB mode, fixed IVs, hand-rolled crypto. -> `weak_crypto`

## 4. Authentication and access control
- Login checks that compare secrets with `==`, accept empty passwords, or never expire sessions. -> `broken_auth`
- An endpoint that acts on an object id from the request without checking the caller owns it, or an admin action with no role check (IDOR). -> `missing_authorization`

## 5. Data exposure
- Returning whole database rows (password hashes), stack traces to the client, logging passwords or tokens. -> `sensitive_data_exposure`

## 6. Race conditions and logic flaws
- Check-then-act on a file or balance with no lock (TOCTOU), double-spend, negative quantities, skipped steps in a workflow. -> `other`

## 7. Configuration
- `debug=True` in production, binding to `0.0.0.0`, `verify=False` on TLS, permissive CORS, world-writable files. -> `other`

## How to judge
- Follow the data: where does it come from (request, file, env, database), and does it reach a dangerous call unchanged?
- A finding needs a concrete line. If you cannot name the line, it is not a finding.
- Do not report style problems, and do not report something safe (for example a query with `?` placeholders).
- Prefer to say nothing over guessing. An empty list is a valid answer.
