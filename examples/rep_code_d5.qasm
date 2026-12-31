/*
 * Distance-5 bit-flip repetition code, 5 rounds of syndrome extraction.
 *
 * Data qubits d[0..4] start in |0>. Ancilla a[i] measures Z(d[i])Z(d[i+1]).
 * As in rep_code_d3.qasm, round 0 is written before the loop, so its detectors
 * compare against the known starting state.
 */
OPENQASM 3.0;
include "stdgates.inc";

qubit[5] d;
qubit[4] a;
bit[4] syn;
bit[5] m;

// Copies the Z-parity of data qubits x and y onto ancilla anc.
gate zz_check x, y, anc {
    cx x, anc;
    cx y, anc;
}

// Round 0.
reset a[0]; reset a[1]; reset a[2]; reset a[3];
zz_check d[0], d[1], a[0];
zz_check d[1], d[2], a[1];
zz_check d[2], d[3], a[2];
zz_check d[3], d[4], a[3];
syn[0] = measure a[0]; syn[1] = measure a[1];
syn[2] = measure a[2]; syn[3] = measure a[3];
#pragma detector syn[0]
#pragma detector syn[1]
#pragma detector syn[2]
#pragma detector syn[3]

// Rounds 1 to 4.
for int r in [1:4] {
    reset a[0]; reset a[1]; reset a[2]; reset a[3];
    zz_check d[0], d[1], a[0];
    zz_check d[1], d[2], a[1];
    zz_check d[2], d[3], a[2];
    zz_check d[3], d[4], a[3];
    syn[0] = measure a[0]; syn[1] = measure a[1];
    syn[2] = measure a[2]; syn[3] = measure a[3];
    #pragma detector syn[0]@r syn[0]@r-1
    #pragma detector syn[1]@r syn[1]@r-1
    #pragma detector syn[2]@r syn[2]@r-1
    #pragma detector syn[3]@r syn[3]@r-1
}

// Final data measurements and boundary detectors.
m[0] = measure d[0]; m[1] = measure d[1]; m[2] = measure d[2];
m[3] = measure d[3]; m[4] = measure d[4];
#pragma detector m[0] m[1] syn[0]
#pragma detector m[1] m[2] syn[1]
#pragma detector m[2] m[3] syn[2]
#pragma detector m[3] m[4] syn[3]
#pragma observable 0 m[0]

// For the fault-tolerance check (ftqasm check --ft, expect ft).
#pragma data_qubits d
#pragma code_distance 5

#pragma expect deterministic
#pragma expect qubits 9
#pragma expect gateset cx
#pragma expect distance 5
#pragma expect ft
