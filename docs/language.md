# The ftqasm language (version 1)

ftqasm reads a subset of OpenQASM 3 plus a few `#pragma` lines. This page is the
reference for what the lexer and parser accept (Phases 1 and 2). Rules that need more
than syntax, such as "a gate body only sees its own arguments", are checked in
Phase 3 and are listed at the end.

**Status: approved by the owner on 2026-12-31.** The decisions made in review are in
the last section.

## Lexical rules

| Token | Form |
|---|---|
| Keywords | `OPENQASM include qubit bit gate measure reset barrier if for int in pi` |
| Identifier | `[A-Za-z_][A-Za-z0-9_]*`, not a keyword. Gate names such as `h` and `cx` are identifiers. |
| Integer | `[0-9]+` |
| Float | `1.5`, `7.`, `.5`, `1.5e-3`, `2e3` |
| String | `"..."` on one line, without escapes |
| Pragma | `#pragma` and the rest of its line, as one token |
| Punctuation | `; , [ ] { } ( ) = == : @ + - * /` |

- Spaces, tabs and both comment styles (`// ...` and `/* ... */`) are skipped.
- Block comments do not nest. An unterminated `/*` is an error.
- Lines and columns are 1-based. A column counts characters, and a tab counts as one.

## Grammar (EBNF)

`{ x }` means zero or more, `[ x ]` means optional, `|` separates choices. Quoted
text is a literal token; `IDENT`, `INT`, `FLOAT`, `STRING` and `PRAGMA` are the
tokens above.

```ebnf
program     = [ "OPENQASM" ( FLOAT | INT ) ";" ] { statement } ;

statement   = include | qubit_decl | bit_decl | gate_def | gate_call
            | measure | reset | barrier | if_stmt | for_stmt | PRAGMA ;

include     = "include" STRING ";" ;
qubit_decl  = "qubit" [ "[" INT "]" ] IDENT ";" ;
bit_decl    = "bit" [ "[" INT "]" ] IDENT ";" ;

gate_def    = "gate" IDENT [ "(" [ ident_list ] ")" ] ident_list
              "{" { gate_call } "}" ;
gate_call   = IDENT [ "(" [ expr_list ] ")" ] ref_list ";" ;

measure     = ref "=" "measure" ref ";" ;
reset       = "reset" ref ";" ;
barrier     = "barrier" [ ref_list ] ";" ;

if_stmt     = "if" "(" ref [ "==" INT ] ")" ( statement | "{" { statement } "}" ) ;
for_stmt    = "for" "int" IDENT "in" "[" signed_int ":" signed_int "]"
              "{" { statement } "}" ;
signed_int  = [ "-" ] INT ;

ref         = IDENT [ "[" expr "]" ] ;
ref_list    = ref { "," ref } ;
ident_list  = IDENT { "," IDENT } ;
expr_list   = expr { "," expr } ;

expr        = expr ( "+" | "-" ) expr
            | expr ( "*" | "/" ) expr
            | "-" expr
            | "(" expr ")"
            | INT | FLOAT | "pi" | IDENT ;
```

**Operator precedence**, from loosest to tightest:

| Operators | Associativity |
|---|---|
| `+ -` | left |
| `* /` | left |
| unary `-` | right |

So `-pi/2*3` is `((-pi) / 2) * 3`, and `1 - 2 - 3` is `(1 - 2) - 3`.

**Notes on the grammar:**

- The `OPENQASM` header is optional. When present, it must come first.
- A gate body holds gate calls only. A `measure`, `reset`, `barrier`, loop or pragma
  inside a gate body is a syntax error.
- In `if (c[i] == n)`, `n` must be `1`. Any other value is a syntax error that names
  the value.
- The grammar accepts any statement, or a `{ ... }` block, as an `if` body. Phase 3
  reports any body that is not exactly one gate call.
- An index is written as an expression (`q[0]`, `q[r]`, `q[i + 1]`). Phase 3 checks
  that it is an integer once loop variables are known.
- The parser stops at the first syntax error, with the line and column of the
  unexpected token.

## Pragmas

The text after `#pragma` is split into words at spaces and commas, so both
`#pragma detector c[0] c[1]` and `#pragma detector c[0], c[1]` work. Pragmas may
appear anywhere a statement can, except inside a gate body.

```ebnf
pragma      = "detector" bit_ref { bit_ref }
            | "observable" INT bit_ref { bit_ref }
            | "expect" expectation ;

bit_ref     = IDENT "[" INT "]" [ "@" IDENT [ "-" INT ] ] ;   (* no spaces inside *)

expectation = "deterministic"
            | "qubits" INT
            | "gateset" IDENT { IDENT }
            | "equivalent" PATH          (* one word, no spaces or commas *)
            | "distance" INT
            | "ft" ;
```

- A pragma whose first word is not `detector`, `observable` or `expect` is ignored,
  with a warning. `data_qubits` and `code_distance` arrive in Phase 8; until then
  they are ignored in the same way.
- A malformed `detector`, `observable` or `expect` pragma is an error, not a
  warning. A typo in a test assertion should fail loudly, not be skipped.

### Example

```qasm
OPENQASM 3.0;
include "stdgates.inc";

qubit[2] q;
bit[2] c;

h q[0];
cx q[0], q[1];
c[0] = measure q[0];
c[1] = measure q[1];

#pragma detector c[0] c[1]
#pragma expect deterministic
```

## Bit references and the measurement record

The compiler keeps a **measurement record**: one numbered list of every measurement,
in the order the measurements happen once loops are unrolled. Every `bit_ref`
resolves to one entry in that list. Loops re-measure into the same classical bits,
so `s[0]` can name a different record entry in each iteration. The `@` suffix says
which one.

| Reference | Meaning |
|---|---|
| `c[i]` | the latest measurement of `c[i]` before the pragma |
| `c[i]@r` | the latest measurement of `c[i]` made so far in the current iteration of the loop whose variable is `r` |
| `c[i]@r-k` | the last measurement of `c[i]` made in iteration `r - k` of that loop |

Rules:

- `r` must be the variable of a `for` loop that encloses the pragma. With nested
  loops, any enclosing loop's variable may be used.
- An iteration is named by the value its loop variable takes. So in
  `for int r in [1:2]`, the first iteration is `r = 1`.
- **The code just before a loop counts as iteration `start - 1`.** So in a loop's
  first iteration, `c[i]@r-1` means the last measurement of `c[i]` made before the
  loop began. A reference further back than that (`@r-2` in the first iteration) is
  an error.
- It is an error if the named measurement does not exist: the bit was never measured,
  or was not measured in the named iteration.
- `@` used outside a loop, or naming a variable that is not an enclosing loop's, is
  an error.

### Worked example

```qasm
for int r in [0:2] {
    s[0] = measure a[0];
    #pragma detector s[0]@r s[0]@r-1
}
```

The loop makes record entries 0, 1 and 2, one per iteration. In iteration `r = 2`,
the detector is `{record 2, record 1}`. In iteration `r = 1`, it is
`{record 1, record 0}`. In iteration `r = 0`, `s[0]@r-1` names iteration `-1`, which
is the code before the loop. That code measures nothing here, so this is an error.

`examples/rep_code_d3.qasm` avoids the error by writing round 0 before a
`for int r in [1:2]` loop. In iteration `r = 1`, `s[0]@r-1` is then round 0's
measurement.

## Decisions made in review (2026-12-31)

1. **`@r-1` in a loop's first iteration** refers to the last measurement before the
   loop, as described above. This replaces the plan's original rule, under which any
   reference before the first iteration was an error. That rule made a looped
   repetition code impossible to write. The other options considered were keeping
   the strict rule, or adding optional references (`@r-1?`) that are dropped in the
   first iteration. The second was rejected because a detector could silently
   change size.
2. **Pragma separators:** spaces, commas, or both.
3. **An unknown `expect` assertion is an error.** Unknown pragma names stay warnings.
4. **`if` conditions** accept only `== 1`, or no comparison at all.
