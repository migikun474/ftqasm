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
