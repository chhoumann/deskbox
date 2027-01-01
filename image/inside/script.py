"""The tool that runs a small Python script, and the language of these scripts."""
import ast
import contextlib
import faulthandler
import math
import os
import signal
import symtable
import traceback
from pathlib import Path
from typing import Any, cast

import pictures
import x11
from answer import LONGEST, Answer, Problem
from hands import LINE, TYPES, Hands, shorten

# Characters of a script's output. Numbers take about a token for two characters, and Claude Code warns about a tool's
# output from 10,000 tokens on.
PRINTED = 20_000
SYNTAX = (ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For, ast.While, ast.If, ast.Break,
          ast.Continue, ast.Pass, ast.FunctionDef, ast.Return, ast.Global, ast.Nonlocal, ast.Assert, ast.arguments,
          ast.arg, ast.Lambda, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Call, ast.keyword, ast.IfExp,
          ast.NamedExpr, ast.Subscript, ast.Slice, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Starred, ast.ListComp,
          ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.JoinedStr, ast.FormattedValue,
          ast.Constant, ast.Name, ast.Attribute, ast.expr_context, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)
# Methods of plain values. format is left out, because its text can reach any attribute.
METHODS = {*"""append extend insert pop remove sort reverse index count copy clear keys values items get update
    setdefault add discard union split splitlines strip lstrip rstrip join lower upper replace startswith endswith
    isdigit find""".split(), *(name for name in dir(math) if not name.startswith("_"))}
BUILTINS = {f.__name__: f for f in (abs, all, any, bool, dict, divmod, enumerate, filter, float, int, len, list, map,
                                    max, min, range, reversed, round, set, sorted, str, sum, tuple, zip)}
OWN = {*dir(Hands), *BUILTINS, "print", "math"}  # the names that every script has
HELPERS = Path("/tmp/deskbox-helpers")  # a file for each function that scripts defined
MISSING = " is not available in scripts."


class Timeout(Exception):
    pass


def looks_at_type(node: ast.AST) -> bool:
    """Whether this uses what a call of type returns, as in print(type(x)) and type(x) == str. As a function of Python
    that tells the kind of a value, and here it would type every x that is a text into the app."""
    return isinstance(node, (ast.Assign, ast.Attribute, ast.Call, ast.Compare, ast.FormattedValue)) and any(
        isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "type"
        for call in ast.iter_child_nodes(node))


def unknown(code: str) -> set[str]:
    """The names in a script that get a value nowhere in it, and that no script has from the start or from earlier."""
    tables = [symtable.symtable(code, "script", "exec")]
    for table in tables:  # grows
        tables += table.get_children()
    symbols = [symbol for table in tables for symbol in table.get_symbols()]
    given = {symbol.get_name() for symbol in symbols
             if symbol.is_assigned() or symbol.is_parameter() or symbol.is_imported()}
    return {symbol.get_name() for symbol in symbols} - given - OWN - {file.stem for file in HELPERS.glob("*.py")}


def parsed(code: str) -> ast.Module:
    """Refuses everything that could reach outside the functions a script gets. Without attributes other than METHODS,
    and without imports, no value leads to a file, a process or the network."""
    try:
        tree = ast.parse(code, "script")
        compile(tree, "script", "exec")  # finds more, such as a return outside a function
    except SyntaxError as error:
        raise Problem(f"Line {error.lineno}: {error.msg}. Nothing was sent.") from None
    except (ValueError, RecursionError, MemoryError) as error:  # a null character, or nested too deeply
        raise Problem(f"The script cannot be read: {error}. Nothing was sent.") from None
    found = list[tuple[int, str]]()  # the line of each problem, and what it is
    parts = set[ast.AST]()  # of syntax that is refused already, such as the names in an import
    for node in ast.walk(tree):
        what = ""
        if looks_at_type(node):
            what = f"{TYPES}. To see what a value is, print it."
        elif not isinstance(node, SYNTAX):
            if node not in parts:
                what = type(node).__name__.lower() + MISSING
            parts.update(part for part in ast.iter_child_nodes(node) if not isinstance(part, (ast.stmt, ast.expr)))
        elif isinstance(node, ast.Attribute) and node.attr not in METHODS:
            what = f".{node.attr}{MISSING}"
        elif (name := next((getattr(node, f) for f in ("id", "name", "arg") if hasattr(node, f)), "") or ""
              ).startswith("__"):
            what = name + MISSING
        if what:
            found.append((getattr(node, "lineno", 0), what))
    if found:
        # A name that does not exist is no reason to refuse a script, because the script may never come to it.
        missing = unknown(code)
        found += [(node.lineno, node.id + MISSING) for node in ast.walk(tree)
                  if isinstance(node, ast.Name) and node.id in missing]
        lines = dict[str, int]()  # the first of each problem
        for line, what in sorted(found, key=lambda problem: problem[0]):
            lines.setdefault(what, line)
        raise Problem("\n".join(f"Line {line}: {what}" for what, line in lines.items()) + " Nothing was sent.")
    return tree


# What changes a list, dict or set in place.
CHANGES = {*"append extend insert pop remove sort reverse clear update setdefault add discard".split()}


def constants(tree: ast.Module) -> dict[str, ast.stmt]:
    """What a script sets once, outside its functions, to a plain value, and never changes."""
    outside: list[ast.AST] = [*tree.body]
    for node in outside:  # grows
        if not isinstance(node, (ast.FunctionDef, ast.Lambda)):
            outside += ast.iter_child_nodes(node)
    given = [node.id for node in outside if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]
    changed = {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.value, ast.Name):
            if node.attr in CHANGES if isinstance(node, ast.Attribute) else isinstance(node.ctx, ast.Store):
                changed.add(node.value.id)
    found = dict[str, ast.stmt]()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value and plain(node.value):
            names = [name.id if isinstance(name, ast.Name) else ""
                     for name in (node.targets if isinstance(node, ast.Assign) else [node.target])]
            if all(given.count(name) == 1 and name not in changed for name in names):  # the line stays as a whole
                found |= dict.fromkeys(names, node)
    return found


def plain(node: ast.expr) -> bool:
    with contextlib.suppress(ValueError, TypeError):
        ast.literal_eval(node)
        return True
    return False


def globals_of(table: symtable.SymbolTable) -> set[str]:
    """The names that a function and those in it take from outside, or that its default values use."""
    outer = table.get_type() == "module"
    return {symbol.get_name() for symbol in table.get_symbols()
            if symbol.is_global() or outer and symbol.is_referenced()}.union(*map(globals_of, table.get_children()))


def keep(tree: ast.Module) -> list[str]:
    """Saves the functions of a script for later ones, and says which do not stay. This happens before the script runs,
    so it does not matter how that ends. The newest function of a name counts.
    Each is saved inside a function that holds the constants it uses, so they are its own. Loading it computes nothing
    but plain values, and gives a name to nothing but the function."""
    HELPERS.mkdir(exist_ok=True)
    fixed, notes = constants(tree), list[str]()
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    for name, original in functions.items():
        function = cast(ast.FunctionDef, ast.parse(ast.unparse(original)).body[0])
        function.returns = None  # annotations would be computed too
        for argument in (node for node in ast.walk(function.args) if isinstance(node, ast.arg)):
            argument.annotation = None
        file, why = HELPERS / f"{name}.py", ""
        if name in OWN:
            why = "scripts already have a function of that name"
        elif function.decorator_list:
            why = "it has a decorator"
        elif not all(plain(value) or isinstance(value, ast.Name) and value.id in fixed
                     for value in (*function.args.defaults, *function.args.kw_defaults) if value):
            why = "one of its default values is computed"
        if why:
            notes.append(f"{name} does not stay for later scripts: {why}.")
            file.unlink(missing_ok=True)  # an older one would answer in its place
            continue
        used = globals_of(symtable.symtable(ast.unparse(function), "script", "exec"))
        made = ast.parse(f"def {name}():\n    return {name}\n{name} = {name}()")
        cast(ast.FunctionDef, made.body[0]).body[:0] = [*(fixed[n] for n in fixed if n in used), function]
        part = file.with_suffix(f".{os.getpid()}")
        part.write_text(ast.unparse(made))
        part.replace(file)
    return notes


def quoted(source: str, line: int | None) -> str:
    return repr(shorten(source.splitlines()[(line or 1) - 1].strip(), LINE))


class Output:
    """What a script prints. It never holds more than it can return."""

    def __init__(self) -> None:
        self.kept, self.left_out = "", 0

    def print(self, *values: Any, sep: str = " ", end: str = "\n") -> None:
        self.kept += sep.join(map(str, values)) + end
        if (more := len(self.kept) - PRINTED) > 0:
            self.kept = self.kept[:PRINTED // 2] + self.kept[PRINTED // 2 + more:]
            self.left_out += more


def run(code: str, seconds: int) -> str:
    """All that a script can say leaves through one of the calls of shorten here."""
    try:
        tree = parsed(code)
    except Problem as problem:
        raise Problem(shorten(str(problem), PRINTED)) from None
    not_kept = keep(tree)
    hands, output = Hands(), Output()
    names = {name: getattr(hands, name) for name in dir(hands) if not name.startswith("_")}

    def stop(*_: Any) -> None:
        raise Timeout(f"The script was still running after {seconds} seconds")

    signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    stopped = ""
    known = {**names, "print": output.print, "math": math, "__builtins__": BUILTINS}
    sources, parts = {"script": code}, [tree]
    for part in parts:  # grows by the functions of earlier scripts that this one names, and those that they name
        for name in {node.id for node in ast.walk(part) if isinstance(node, ast.Name)}:
            file = HELPERS / f"{name}.py"
            if file.name not in sources and file.exists():
                sources[file.name] = file.read_text()
                parts.append(ast.parse(sources[file.name]))
                exec(compile(parts[-1], file.name, "exec"), known)
    quotable = not any("fill_field" in source for source in sources.values())  # a line can hold a password
    try:
        exec(compile(tree, "script", "exec"), known)
    except Exception as error:
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename in sources]
        inner = [frame for frame in frames if frame.filename == "script"][-1:]
        if frames[-1:] != inner:  # in a function that an earlier script defined
            inner.append(frames[-1])
        kind = "" if isinstance(error, (Problem, Timeout)) else f"{type(error).__name__}: "
        places = [(f"line {frame.lineno}" if frame.filename == "script" else frame.name) + (
            f", {quoted(sources[frame.filename], frame.lineno)}" if quotable else "") for frame in inner]
        where = ", in ".join(places) or "the start"
        sent = "; ".join(shorten(item, LINE) for item in hands._sent[-5:]) or "nothing"
        why = f"{kind}{error}".replace(" Nothing was sent.", "")  # true for this step, not for those before it
        stopped = (f"Stopped at {where}: {shorten(why, PRINTED // 4)}\n"
                   f"{len(hands._sent)} inputs were sent, the last ones: {sent}")
    finally:
        signal.alarm(0)
        x11.clean_up()
    hands._notes += not_kept
    if hands._unread:
        hands._notes.append("The app does not say what these fields hold, so check them in the screenshot: "
                            + ", ".join(hands._unread))
    notes = shorten("".join(f"Note: {note}\n" for note in hands._notes), PRINTED // 4)
    said = shorten(output.kept, PRINTED - len(stopped) - len(notes), output.left_out)
    said += "\n" * bool(notes and said and not said.endswith("\n")) + notes
    if stopped:
        raise Problem(f"{stopped}\n{said}".rstrip("\n"))
    return said.rstrip("\n") or "(finished, printed nothing)"


def script(code: str, seconds: int = 60, client: str = "") -> Answer:
    if not 1 <= seconds <= LONGEST:
        raise Problem(f"seconds must be between 1 and {LONGEST}. Nothing was sent.")
    Path("/proc/self/oom_score_adj").write_text("1000")  # when memory runs out, end the script and not the app
    # For a script that is stuck in a single step and does not notice its own limit: ends this process.
    with open(os.devnull, "w") as unread:
        faulthandler.dump_traceback_later(seconds + 5, exit=True, file=unread)
        try:
            said, failed = run(code, seconds), False
        except Problem as problem:
            said, failed = str(problem), True
        faulthandler.cancel_dump_traceback_later()
    answer = pictures.with_changes(said, client)
    if failed:
        raise Problem(answer.text, answer.pictures)
    return answer
