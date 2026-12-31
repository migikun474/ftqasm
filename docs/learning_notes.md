# Learning notes

## Phase 0: Scaffold

**What this phase does.** It sets up an empty but installable Python package, a
command-line tool with four placeholder sub-commands, and automatic checks that run
on GitHub every time code is pushed.

**The one idea to explain in an interview: a compiler is a pipeline of passes.**
`ftqasm` will be built as a chain: source text → tokens (lexer) → tree (parser) →
checked tree (semantic analysis) → flat list of operations (IR) → output (Stim or
OpenQASM). Each stage has one job and its own tests, and each module in `src/ftqasm/`
is one stage. Fault-tolerance checking is just one more pass over the IR, which is why
it can point back at source lines.

**A tiny worked example.**

```
h q[0];           // source text
H, IDENT q, [ 0 ] // tokens (lexer, Phase 1)
GateCall("h", [q[0]], line=1, col=1)   // AST node (parser, Phase 2)
Gate("h", qubits=(0,))                 // IR (lowering, Phase 4)
H 0                                    // Stim output (Phase 5)
```

## Phase 1: Lexer

**What this phase does.** The lexer reads the program as plain characters and cuts it
into *tokens*: the smallest meaningful pieces, such as a keyword (`measure`), a name
(`q`), a number (`3.0`) or a symbol (`[`). It throws away spaces and comments, and it
records where each token starts, so every later error can say "line 14, column 3".

**The one idea to explain in an interview: a lexer is a set of regular expressions
tried in a fixed order, longest-or-first match wins.** PLY tries function rules in the
order they are written, then plain string rules from longest to shortest. That order
is the whole design: `FLOAT` comes before `INT` so `1.5` is not read as `1` then `.5`;
`==` is tried before `=`; `//` (a comment) is tried before `/` (divide); and names are
matched by one rule, then looked up in a keyword table, so `pin` is a name but `pi`
is a keyword.

**Columns:** PLY gives each token its offset from the start of the file (`lexpos`).
The column is that offset minus the position of the last newline before it.

**A tiny worked example.**

```
c[0] = measure q[0];
```

becomes

```
IDENT c (1:1)  LBRACKET (1:2)  INT 0 (1:3)  RBRACKET (1:4)
EQUALS (1:6)   MEASURE (1:8)   IDENT q (1:16) LBRACKET (1:17)
INT 0 (1:18)   RBRACKET (1:19) SEMI (1:20)
```

The lexer does not know that this is a measurement. It only knows the pieces; putting
them together into "measure qubit q[0] into bit c[0]" is the parser's job (Phase 2).
