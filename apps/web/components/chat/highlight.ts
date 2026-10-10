// A tiny line-at-a-time syntax highlighter for diffs (no dependency): comments, strings, numbers, keywords,
// types/components, JSX/HTML tags and punctuation for the languages the projects use. Good enough to read a
// diff; it never tries to be a parser (multi-line comments/strings are only caught on lines that open them).

export type Tok = { t: string; c?: TokKind };
export type TokKind = "kw" | "str" | "com" | "num" | "type" | "fn" | "tag" | "attr" | "punct" | "lit";

export type Lang = "ts" | "py" | "css" | "json" | "sh" | "yaml" | "md" | "sql" | "plain";

export function langOf(path: string): Lang {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  if (["ts", "tsx", "js", "jsx", "mjs", "cjs", "mts", "cts", "java", "c", "cc", "cpp", "h", "hpp", "go", "rs", "swift", "kt", "dart"].includes(ext)) return "ts";
  if (["py", "pyi"].includes(ext)) return "py";
  if (["css", "scss", "sass", "less"].includes(ext)) return "css";
  if (["json", "jsonc"].includes(ext)) return "json";
  if (["sh", "bash", "zsh", "fish", "env", "toml", "ini", "cfg"].includes(ext) || path.endsWith("Dockerfile")) return "sh";
  if (["yml", "yaml"].includes(ext)) return "yaml";
  if (["md", "mdx", "txt"].includes(ext)) return "md";
  if (ext === "sql") return "sql";
  return "plain";
}

const KW: Record<Lang, Set<string>> = {
  ts: new Set(
    "import export from default const let var function return if else for while do switch case break continue new class extends implements interface type enum public private protected readonly static async await yield try catch finally throw typeof instanceof in of as satisfies keyof void delete this super null undefined true false fn pub mut impl struct use mod match func package defer go range".split(" "),
  ),
  py: new Set(
    "def class return if elif else for while in not and or is import from as with try except finally raise pass break continue lambda yield async await global nonlocal assert del None True False self".split(" "),
  ),
  css: new Set("important media supports keyframes from to import layer theme apply utility".split(" ")),
  json: new Set("true false null".split(" ")),
  sh: new Set("if then else elif fi for in do done while case esac function return export local echo cd set unset source true false".split(" ")),
  yaml: new Set("true false null yes no on off".split(" ")),
  md: new Set(),
  sql: new Set(
    "select from where insert into update delete create table alter drop index on join left right inner outer group by order having limit as and or not null is in values set primary key references default policy grant using with returning".split(" "),
  ),
  plain: new Set(),
};

const RULES: Record<Lang, RegExp> = (() => {
  const str = `"(?:[^"\\\\]|\\\\.)*"?|'(?:[^'\\\\]|\\\\.)*'?|\`(?:[^\`\\\\]|\\\\.)*\`?`;
  const num = `\\b(?:0x[0-9a-fA-F_]+|\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?)(?:n|px|rem|em|ms|s|%|vh|vw|deg)?\\b`;
  const id = `[A-Za-z_$][\\w$-]*`;
  return {
    ts: new RegExp(`(\\/\\/.*|\\/\\*.*?(?:\\*\\/|$))|(${str})|(${num})|(<\\/?[A-Za-z][\\w.-]*)|(${id})|([{}()\\[\\];,.<>=+\\-*/!?:&|%^~@#])`, "g"),
    py: new RegExp(`(#.*)|([rbfu]{0,2}${str})|(${num})|(@[\\w.]+)|(${id})|([{}()\\[\\];,.<>=+\\-*/!?:&|%^~])`, "g"),
    css: new RegExp(`(\\/\\*.*?(?:\\*\\/|$)|\\/\\/.*)|(${str})|(#[0-9a-fA-F]{3,8}\\b|${num})|(@[\\w-]+|[.#][\\w-]+(?=[^;]*\\{|\\s*,))|(${id})|([{}()\\[\\];,.:>+~*])`, "g"),
    json: new RegExp(`(\\/\\/.*)|(${str})|(${num})|((?!x)x)|(${id})|([{}\\[\\],:])`, "g"),
    sh: new RegExp(`(#.*)|(${str})|(${num})|(\\$\\{?[\\w]+\\}?)|(${id})|([|&;<>(){}=])`, "g"),
    yaml: new RegExp(`(#.*)|(${str})|(${num})|(^\\s*-?\\s*[\\w.-]+(?=:))|(${id})|([:{}\\[\\],|>-])`, "g"),
    md: new RegExp(`(<!--.*?(?:-->|$))|(\`[^\`]*\`?)|(^#{1,6}\\s.*)|(\\*\\*[^*]+\\*\\*|\\[[^\\]]*\\]\\([^)]*\\))|(${id})|([*_>\\-])`, "g"),
    sql: new RegExp(`(--.*)|(${str})|(${num})|((?!x)x)|(${id})|([(),;.=<>*])`, "g"),
    plain: /$^/g,
  };
})();

export function tokenize(line: string, lang: Lang): Tok[] {
  if (lang === "plain" || line.length > 2000) return [{ t: line }];
  const re = RULES[lang];
  const kw = KW[lang];
  const out: Tok[] = [];
  let last = 0;
  re.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(line))) {
    if (m[0] === "") {
      re.lastIndex++;
      continue;
    }
    if (m.index > last) out.push({ t: line.slice(last, m.index) });
    const [all, com, str, num, special, word] = m;
    let c: TokKind | undefined;
    if (com) c = "com";
    else if (str) c = lang === "md" ? "lit" : "str";
    else if (num) c = lang === "md" ? "kw" : "num";
    else if (special) c = lang === "py" || lang === "sh" ? "attr" : lang === "yaml" ? "attr" : lang === "md" ? "fn" : lang === "css" ? "kw" : "tag";
    else if (word) {
      const lower = lang === "sql" ? word.toLowerCase() : word;
      if (kw.has(lower)) c = "kw";
      else if (lang === "json" && line[m.index - 1] === '"') c = undefined;
      else if (/^[A-Z][a-z0-9]/.test(word) && lang !== "md") c = "type";
      else if (line[m.index + word.length] === "(") c = "fn";
      else if (lang === "css" && line[m.index + word.length] === ":") c = "attr";
    } else c = "punct";
    out.push({ t: all, c });
    last = m.index + all.length;
  }
  if (last < line.length) out.push({ t: line.slice(last) });
  return out;
}

export const TOK_COLOR: Record<TokKind, string> = {
  kw: "#c4a7ff",
  str: "#a5e8b8",
  com: "rgb(255 255 255 / 0.32)",
  num: "#ffc38a",
  type: "#7dd3fc",
  fn: "#93b4ff",
  tag: "#f9a8d4",
  attr: "#fcd58a",
  punct: "rgb(255 255 255 / 0.45)",
  lit: "#a5e8b8",
};

/* ------------------------------- unified diff ------------------------------- */

export interface DiffLine {
  kind: "add" | "del" | "ctx" | "hunk" | "meta";
  text: string;
  old?: number;
  new?: number;
}

export interface DiffFile {
  path: string;
  oldPath?: string;
  status: "modified" | "added" | "deleted" | "renamed";
  adds: number;
  dels: number;
  lines: DiffLine[];
  binary?: boolean;
}

export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  let cur: DiffFile | null = null;
  let o = 0;
  let n = 0;
  for (const raw of diff.replace(/\r\n/g, "\n").split("\n")) {
    if (raw.startsWith("diff --git")) {
      const m = /^diff --git a\/(.+?) b\/(.+)$/.exec(raw);
      cur = { path: m?.[2] ?? raw.slice(11), oldPath: m?.[1], status: "modified", adds: 0, dels: 0, lines: [] };
      files.push(cur);
      continue;
    }
    if (!cur) {
      // a bare hunk without a git header
      if (raw.startsWith("--- ") || raw.startsWith("+++ ") || raw.startsWith("@@")) {
        cur = { path: "changes", status: "modified", adds: 0, dels: 0, lines: [] };
        files.push(cur);
      } else continue;
    }
    if (raw.startsWith("new file")) cur.status = "added";
    else if (raw.startsWith("deleted file")) cur.status = "deleted";
    else if (raw.startsWith("rename from")) cur.status = "renamed";
    else if (raw.startsWith("Binary files")) cur.binary = true;
    else if (raw.startsWith("+++ ")) {
      const p = raw.slice(4).replace(/^b\//, "");
      if (p !== "/dev/null") cur.path = p;
    } else if (raw.startsWith("--- ")) {
      /* old path: already known from the header */
    } else if (raw.startsWith("@@")) {
      const m = /@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw);
      o = m ? +m[1] : 0;
      n = m ? +m[2] : 0;
      cur.lines.push({ kind: "hunk", text: raw });
    } else if (raw.startsWith("+")) {
      cur.adds++;
      cur.lines.push({ kind: "add", text: raw.slice(1), new: n++ });
    } else if (raw.startsWith("-")) {
      cur.dels++;
      cur.lines.push({ kind: "del", text: raw.slice(1), old: o++ });
    } else if (raw.startsWith(" ") || (raw === "" && cur.lines.length)) {
      cur.lines.push({ kind: "ctx", text: raw.slice(1), old: o++, new: n++ });
    } else if (raw.startsWith("\\")) cur.lines.push({ kind: "meta", text: raw });
  }
  // drop trailing empty context lines produced by the final newline
  for (const f of files) while (f.lines.length && f.lines[f.lines.length - 1].kind === "ctx" && !f.lines[f.lines.length - 1].text) f.lines.pop();
  return files;
}

export function diffStats(diff: string): { files: number; adds: number; dels: number } {
  let files = 0;
  let adds = 0;
  let dels = 0;
  for (const l of diff.split("\n")) {
    if (l.startsWith("diff --git")) files++;
    else if (l.startsWith("+") && !l.startsWith("+++")) adds++;
    else if (l.startsWith("-") && !l.startsWith("---")) dels++;
  }
  return { files, adds, dels };
}
