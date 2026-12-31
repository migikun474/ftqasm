// Bell pair: the two measurement results always agree.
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
#pragma expect qubits 2
#pragma expect gateset h cx
