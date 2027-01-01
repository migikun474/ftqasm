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

## Phase 2: Parser and AST

**What this phase does.** The parser takes the lexer's flat stream of tokens and finds
the structure in it: "this is a gate call to `cx` on `q[0]` and `q[1]`", "these four
statements are the body of a loop". The result is an *abstract syntax tree* (AST): a
tree of small Python objects, one per construct, each remembering its line and column.

**The one idea to explain in an interview: precedence and associativity decide the
shape of the tree, not the order of the text.** `-pi/2*3` could be grouped many ways.
The grammar's precedence table says unary minus binds tightest, then `*` and `/`, then
`+` and `-`, and that `*` and `/` group left to right. So the tree is
`((-pi) / 2) * 3`. In PLY this is the `precedence` tuple: when the parser has read
`-pi / 2` and sees `*`, it must choose to "reduce" (finish `(-pi)/2` first) or
"shift" (read `2 * 3` first). The table settles the choice. A test checks that the
grammar has no unresolved shift/reduce conflicts.

**A tiny worked example.**

```
rz(-pi/2*3) q;
```

parses to

```
GateCall name='rz' qubits=(q)
  params: BinOp '*'
            left:  BinOp '/'
                     left:  UnaryOp '-' (Pi)
                     right: Number 2
            right: Number 3
```

Pragmas are handled differently. The lexer keeps `#pragma detector s[0]@r s[0]@r-1`
as one token. A small hand-written parser then splits it into words and turns each
word into a `BitRef(name, index, iteration, offset)`. Keeping pragmas out of the main
grammar means the OpenQASM grammar stays standard, and the pragma syntax can change
without touching it.

## Phase 3: Semantic analysis

**What this phase does.** The parser only knows whether the *shape* of the program is
right. `cx q[0], q[0];` has a perfect shape but is meaningless: a CNOT needs two
different qubits. Semantic analysis checks meaning. Is every name declared? Is every
index in range? Does each gate get the right number of qubits? Does each detector
refer to a measurement that actually happened? It reports all the problems at once,
each with its line and column.

**The one idea to explain in an interview: symbol tables and scopes.** The checker
keeps a table of every name it has seen: registers with their kind and size, and gates
with their number of parameters and qubits. Looking a name up in the table answers
"is this declared, and what is it?". A *scope* limits which names are visible. Inside
`gate zz_check x, y, anc { ... }`, only `x`, `y`, `anc` and gate names are visible,
not the registers. That is what makes a gate reusable: its body cannot secretly
depend on `d[0]`.

A second idea: **recursion is a cycle in a graph.** Draw an arrow from each gate to
every gate its body calls. A gate is recursive exactly when following arrows can lead
back to it. A depth-first search finds such a cycle and prints it, e.g.
`recursive gate definition: a -> b -> a`.

**A tiny worked example.**

```qasm
qubit[2] q;
bit[2] c;
for int r in [0:2] {
    c[0] = measure q[0];
    #pragma detector c[0]@r c[0]@r-1
}
```

The checker walks the loop three times. At `r = 0`, `c[0]@r-1` asks for the last
measurement of `c[0]` before the loop, and there is none. So it reports:

```
5:29: error: 'c[0]@r-1' refers to the last measurement of c[0] before the loop,
but c[0] is not measured before the loop (at r = 0)
```

Adding one `c[0] = measure q[0];` before the loop fixes it.

## Phase 4: Lowering to IR

**What this phase does.** The AST still looks like the source: loops, gate
definitions, names like `syn[0]@r-1`. Back ends want something simpler, a straight
list of instructions on numbered qubits. Lowering produces that list, the
*intermediate representation* (IR). It unrolls every loop, replaces every custom gate
with its body, numbers the qubits, and turns every detector into a list of
measurement numbers.

**The one idea to explain in an interview: the measurement record.** Every
measurement the circuit makes gets the next number: rec[0], rec[1], and so on. A
detector is just a set of those numbers whose results must XOR to 0 when there is no
noise. In a loop, `syn[0]` is re-measured every round, so the *name* is ambiguous but
the *record number* is not. Stim uses the same idea: its `DETECTOR rec[-1] rec[-3]`
counts backwards from the latest measurement. Phase 5 converts our absolute numbers to
that relative form.

A second idea: **inlining with substitution.** Calling `zz_check d[0], d[1], a[0]`
binds the body's `x, y, anc` to qubits 0, 1, 3 and copies the body. Each copied
operation remembers both the call site and the body line, so a later warning can say
"in gate 'zz_check' (line 18), called at line 25".

**A tiny worked example.**

```qasm
syn[0] = measure a[0];          // rec[0]
for int r in [1:2] {
    syn[0] = measure a[0];      // r=1: rec[1]   r=2: rec[2]
    #pragma detector syn[0]@r syn[0]@r-1
}
```

lowers to

```
measure 3 -> rec[0] (syn[0])
measure 3 -> rec[1] (syn[0])
detector rec[1] rec[0]
measure 3 -> rec[2] (syn[0])
detector rec[2] rec[1]
```

Each detector compares one round's syndrome with the round before it. If the two
differ, an error happened in between.

## Phase 5: Back ends and noise models

**What this phase does.** It turns the IR into two real outputs. **Stim** is a fast
simulator of stabilizer circuits; with noise added, it is how we will test error
correction. **OpenQASM 3** is a flat program that IBM hardware can run through Qiskit.
The noise models decide where errors are added to the Stim circuit, and how likely
each one is.

**The one idea to explain in an interview: why Stim only takes Clifford gates, and
why that is enough for QEC.** Clifford gates (H, S, CNOT and their products) map Pauli
errors to Pauli errors. An X error before a CNOT's control becomes X on both qubits
after it. So a simulator can track a circuit with n qubits as a small table (a
*stabilizer tableau*) instead of a vector of 2ⁿ amplitudes. That is the
Gottesman–Knill theorem, and it is why Stim can simulate thousands of qubits.
Syndrome-extraction circuits are entirely Clifford, so nothing is lost. A `t` gate is
not Clifford, so the Stim target rejects it. `rz(pi/2)` is Clifford (it is `S` up to
a global phase), so it is accepted.

**A tiny worked example: what noise looks like.** With `--noise depolarizing:0.001`,
the Bell circuit becomes

```
H 0
DEPOLARIZE1(0.001) 0      after a 1-qubit gate: a random X, Y or Z, total prob. 0.001
TICK                      end of time step
CX 0 1
DEPOLARIZE2(0.001) 0 1    after a 2-qubit gate: one of the 15 non-identity 2-qubit Paulis
TICK
X_ERROR(0.001) 0          before a measurement: the result is flipped with prob. 0.001
M 0
X_ERROR(0.001) 1
M 1
DETECTOR rec[-2] rec[-1]  the two results should agree
```

The SI1000 model is "superconducting inspired": measurement is the noisiest
operation (5p) and single-qubit gates are the cleanest (p/10). Qubits also pick up
noise while they wait during a measurement (2p), because measurement is slow on that
hardware.

## Phase 6: Circuit test runner

**What this phase does.** Each circuit file can now carry its own tests as
`#pragma expect` lines, and `ftqasm test examples/` runs them all, like `pytest` for
circuits. A test can say the circuit is deterministic without noise, uses exactly 5
qubits, uses only certain gates, or is equivalent to another file.

**The one idea to explain in an interview: what "equivalent" can mean for a QEC
circuit.** For a circuit with no measurements, equivalence is exact: two Clifford
circuits are the same exactly when their stabilizer tableaux are equal, and Stim
computes the tableau directly. Once there are measurements, resets and detectors,
"same unitary" no longer applies. So we ask a practical question instead: do the two
circuits have the same detectors, and does every possible fault produce the same
detection events with the same probability? Stim's *detector error model* answers
that. It lists every error mechanism as "these detectors and observables flip, with
probability p". It is weaker than full equivalence, because it is tied to one noise
model, but it is exactly what a decoder sees.

**A tiny worked example.** In a one-round repetition code, the ancilla collects the
parity of d[0] and d[1]:

```qasm
cx d[0], a;    // correct: copy d[0]'s parity onto the ancilla
cx a, d[0];    // swapped: the ancilla is |0>, so this does nothing
```

Both versions are deterministic without noise: every detector is always 0. But under
noise the swapped one behaves differently, and the runner says so:

```
expect equivalent other.qasm: FAIL (the detector error models differ ...:
error D0 D1 has probability 0.00153227 here, 0.0025292 there)
```

This is why the `deterministic` test alone is not enough.

## Phase 7: Detector inference

**What this phase does.** Writing detectors by hand is tedious and easy to get wrong,
especially for a surface code with 24 of them. Now, if a file has no
`#pragma detector` lines, ftqasm finds the detectors itself, by simulation plus a
little linear algebra.

**The one idea to explain in an interview: detectors are a null space over GF(2).**
Run the noiseless circuit many times and write each run's measurement results as a
row of 0s and 1s (after XORing with one reference run). A set of measurements is a
valid detector exactly when its XOR is 0 in every row. In matrix terms, the vector
v marking the set satisfies M v = 0 (mod 2). So the detectors are the null space of
M over GF(2), and Gaussian elimination with XOR finds it. Any basis of that space
works mathematically, but decoders want *local* detectors: a syndrome compared with
the same syndrome one round earlier. So we try local candidates first and keep the
ones that are valid and new.

The subtle part is that, without noise, the logical value of a memory experiment
is also always 0, so it sits in the same null space. A detector must never include
it, or the "detector" would see logical errors, which by definition nothing should
see. So the declared observables go into the basis first.

**A tiny worked example** (distance-3 repetition code, 3 rounds). The 9 measurements
are syn[0], syn[1] in each of 3 rounds (rec 0–5), then m[0..2] (rec 6–8). The null
space has dimension 9. The observable m[0] = rec 6 takes one dimension. The
candidates, in order:

```
rec 0, rec 1               first syndromes (data start in |0>)
rec 0+2, 1+3, 2+4, 3+5     same ancilla, consecutive rounds
rec 4+6+7, 5+7+8           last syndrome vs. final data parities
```

That gives 8 detectors, exactly the hand-written ones.

## Phase 8: Fault-tolerance check

**What this phase does.** A circuit can be a perfectly good code on paper and still
fail in practice, because the *circuit* that measures the stabilizers can spread a
single fault onto several data qubits. `ftqasm check --ft` tries every possible
single fault, sees what it does, and warns about the dangerous ones, at the source
line. It also computes the *circuit-level distance*: the fewest faults that cause
an undetected logical error.

**The one idea to explain in an interview: hook errors, and why CNOT order
matters.** An X-stabilizer ancilla does four CNOTs, one to each data qubit. If the
ancilla picks up an error after two of them, the remaining two CNOTs copy it onto
two data qubits. That is a *hook error*: one fault, two data errors. Every surface
code has hooks. The CNOT order decides their *direction*. If the two qubits lie
along the logical operator, one more error completes a logical chain of 3, so the
distance drops from 3 to 2. If they lie across it, the code can still correct it.
Tomita & Svore (2014) fix this by using different orders for X and Z stabilizers.

**A tiny worked example.** In `bad_hook_order.qasm`, Z ancilla z0 does its CNOTs
in the order d2, d1, d5, d4. A Z error on z0 after the second CNOT travels back
through the last two:

```
cx d5, z0;   // Z on the target z0 spreads to the control: Z on d5
cx d4, z0;   //                                            Z on d4
```

The leftover error is Z4 Z5, two neighbours in the middle row. Z3 Z4 Z5 is a
logical Z, so one more Z on d3 completes it. The checker reports:

```
warning: one fault after this cx (I⊗Z ...) flips 2 data qubits
(weight 2 > 1); hook error? (inside gate 'extract', line 53, col 5; ...)
distance: 2 (expected 3)
```

In `surface_d3.qasm`, the Z order d2, d5, d1, d4 makes the hook Z1 Z4 instead: a
vertical pair, across the logical. So the distance stays 3 and there are no warnings.

## Phase 9: Fault-tolerance-aware mapping

**What this phase does.** Real chips only let neighbouring qubits interact. IBM's
heavy-hex chips give each qubit at most 3 neighbours, but a surface-code ancilla
needs to touch 4 data qubits. A *router* fixes this by inserting SWAP gates that
move qubits around. Phase 9 asks whether that routing keeps the code
fault-tolerant, and builds a router that does.

**The one idea to explain in an interview: a SWAP is a two-qubit fault location.**
One fault on a SWAP can damage both qubits it moves. If both are data qubits lined
up along a logical operator, that fault behaves like a badly ordered hook error,
and the distance drops. Qiskit's router does not know about logical operators. It
routes the distance-3 surface code with fewer SWAPs, but every result has distance
2. The ftqasm router re-checks the distance after each SWAP it considers and
prefers SWAPs with an *unused* qubit: a fault there harms only one real qubit,
like an ordinary error. It keeps distance 3, at the cost of more SWAPs. That
trade-off is the result.

**A tiny worked example.** On a line of three physical qubits, `0 – 1 – 2`, a data
qubit on 0 needs a CNOT with an ancilla on 2:

```
SWAP 0 1      // the data walks to qubit 1. If qubit 1 was unused, a fault here
              // only ever hits the data qubit: harmless at distance 3
CX   1 2      // now neighbours
```

If qubit 1 held another data qubit instead, a fault on that SWAP could flip both
data qubits at once. That is exactly the kind of step the router refuses when it
would lower the distance.
