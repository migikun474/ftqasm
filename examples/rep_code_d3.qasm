/*
 * Distance-3 bit-flip repetition code, 3 rounds of syndrome extraction.
 *
 * Data qubits d[0..2] start in |0>. Ancilla a[i] measures the parity Z(d[i])Z(d[i+1]).
 * Round 0 is written outside the loop so that its detectors compare against the
 * known starting state; rounds 1 and 2 compare against the previous round.
 */
OPENQASM 3.0;
include "stdgates.inc";

qubit[3] d;
qubit[2] a;
bit[2] syn;  // syndrome bits, re-measured every round
bit[3] m;    // final data-qubit measurements

// Copies the Z-parity of data qubits x and y onto ancilla anc.
gate zz_check x, y, anc {
    cx x, anc;
    cx y, anc;
}

// Round 0.
reset a[0];
reset a[1];
zz_check d[0], d[1], a[0];
zz_check d[1], d[2], a[1];
syn[0] = measure a[0];
syn[1] = measure a[1];
#pragma detector syn[0]
#pragma detector syn[1]

// Rounds 1 and 2.
for int r in [1:2] {
    reset a[0];
    reset a[1];
    zz_check d[0], d[1], a[0];
    zz_check d[1], d[2], a[1];
    syn[0] = measure a[0];
    syn[1] = measure a[1];
    #pragma detector syn[0]@r syn[0]@r-1
    #pragma detector syn[1]@r syn[1]@r-1
}

// Final data measurements and boundary detectors.
m[0] = measure d[0];
m[1] = measure d[1];
m[2] = measure d[2];
#pragma detector m[0] m[1] syn[0]
#pragma detector m[1] m[2] syn[1]
#pragma observable 0 m[0]

// For the fault-tolerance check (ftqasm check --ft, expect ft).
#pragma data_qubits d
#pragma code_distance 3

#pragma expect deterministic
#pragma expect qubits 5
#pragma expect gateset cx
#pragma expect equivalent rep_code_d3_unrolled.qasm
#pragma expect distance 3
#pragma expect ft
