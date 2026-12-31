/*
 * The same circuit as rep_code_d3.qasm, written out by hand: no loop and no custom
 * gate. `#pragma expect equivalent` checks that the two programs agree.
 */
OPENQASM 3.0;
include "stdgates.inc";

qubit[3] d;
qubit[2] a;
bit[6] syn;  // one bit per syndrome measurement: syn[2r + i] is round r, ancilla i
bit[3] m;

// Round 0.
reset a[0];
reset a[1];
cx d[0], a[0];
cx d[1], a[0];
cx d[1], a[1];
cx d[2], a[1];
syn[0] = measure a[0];
syn[1] = measure a[1];
#pragma detector syn[0]
#pragma detector syn[1]

// Round 1.
reset a[0];
reset a[1];
cx d[0], a[0];
cx d[1], a[0];
cx d[1], a[1];
cx d[2], a[1];
syn[2] = measure a[0];
syn[3] = measure a[1];
#pragma detector syn[2] syn[0]
#pragma detector syn[3] syn[1]

// Round 2.
reset a[0];
reset a[1];
cx d[0], a[0];
cx d[1], a[0];
cx d[1], a[1];
cx d[2], a[1];
syn[4] = measure a[0];
syn[5] = measure a[1];
#pragma detector syn[4] syn[2]
#pragma detector syn[5] syn[3]

// Final data measurements and boundary detectors.
m[0] = measure d[0];
m[1] = measure d[1];
m[2] = measure d[2];
#pragma detector m[0] m[1] syn[4]
#pragma detector m[1] m[2] syn[5]
#pragma observable 0 m[0]

#pragma expect deterministic
#pragma expect equivalent rep_code_d3.qasm
