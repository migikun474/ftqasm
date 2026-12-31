/*
 * A distance-3 rotated surface code with a CNOT order known to cause hook errors.
 * X-basis memory, 3 rounds. This file is meant to FAIL the fault-tolerance check:
 * `ftqasm check --ft` warns at the Z-stabilizer CNOTs below, and the circuit-level
 * distance is 2 instead of 3.
 *
 * Layout and stabilizers are the same as in surface_d3.qasm:
 *
 *            x2
 *     d0 --- d1 --- d2
 *  z2 |  x0  |  z0  |
 *     d3 --- d4 --- d5
 *     |  z1  |  x1  | z3
 *     d6 --- d7 --- d8
 *        x3
 *
 *   Logical Z = Z0 Z1 Z2 (a horizontal row); logical X = X0 X3 X6 (left column).
 *
 * CNOT order. Y. Tomita and K. M. Svore, "Low-distance surface codes under
 * realistic quantum noise", Phys. Rev. A 90, 062320 (2014), arXiv:1404.3747:
 * - Sec. II.1 gives the standard order: top, left, right, bottom, i.e. b, a, d, c,
 *   which on these square plaquettes is top right, top left, bottom right,
 *   bottom left.
 * - Sec. III.2 reports that using this same order for both X- and Z-type
 *   stabilizers lets a single error on a syndrome qubit cause a logical error.
 *   A Z error on a Z-stabilizer ancilla after its first two CNOTs spreads to the
 *   remaining two data qubits, "two horizontally aligned data qubits". Only three
 *   data qubits are needed for a logical Z chain, so one more error completes it.
 *
 * This file uses that old order for both stabilizer types; surface_d3.qasm uses
 * the paper's fix, top right, bottom right, top left, bottom left for Z. A
 * logical Z chain flips the logical X observable, so the failure shows up in an
 * X-basis memory: the data start in |+> and are measured in the X basis.
 */
OPENQASM 3.0;
include "stdgates.inc";

qubit[9] d;
qubit[4] ax;  // X-stabilizer ancillas x0..x3
qubit[4] az;  // Z-stabilizer ancillas z0..z3
bit[4] xsyn;
bit[4] zsyn;
bit[9] m;

// One round of syndrome extraction, after the ancillas are reset.
gate extract d0, d1, d2, d3, d4, d5, d6, d7, d8, x0, x1, x2, x3, z0, z1, z2, z3 {
    h x0; h x1; h x2; h x3;
    // Step 1: X top right, Z top right.
    cx x0, d1; cx x1, d5; cx x3, d7;
    cx d2, z0; cx d4, z1; cx d0, z2;
    // Step 2: X top left, Z top left.
    cx x0, d0; cx x1, d4; cx x3, d6;
    cx d1, z0; cx d3, z1; cx d5, z3;
    // Step 3: X bottom right, Z bottom right.
    cx x0, d4; cx x1, d8; cx x2, d2;
    cx d5, z0; cx d7, z1; cx d3, z2;
    // Step 4: X bottom left, Z bottom left.
    cx x0, d3; cx x1, d7; cx x2, d1;
    cx d4, z0; cx d6, z1; cx d8, z3;
    h x0; h x1; h x2; h x3;
}

// Prepare every data qubit in |+>.
h d[0]; h d[1]; h d[2]; h d[3]; h d[4]; h d[5]; h d[6]; h d[7]; h d[8];

// Round 0. Only the X syndromes are known (all 0) for this starting state.
reset ax[0]; reset ax[1]; reset ax[2]; reset ax[3];
reset az[0]; reset az[1]; reset az[2]; reset az[3];
extract d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
    ax[0], ax[1], ax[2], ax[3], az[0], az[1], az[2], az[3];
xsyn[0] = measure ax[0]; xsyn[1] = measure ax[1];
xsyn[2] = measure ax[2]; xsyn[3] = measure ax[3];
zsyn[0] = measure az[0]; zsyn[1] = measure az[1];
zsyn[2] = measure az[2]; zsyn[3] = measure az[3];
#pragma detector xsyn[0]
#pragma detector xsyn[1]
#pragma detector xsyn[2]
#pragma detector xsyn[3]

// Rounds 1 and 2: every syndrome is compared with the round before.
for int r in [1:2] {
    reset ax[0]; reset ax[1]; reset ax[2]; reset ax[3];
    reset az[0]; reset az[1]; reset az[2]; reset az[3];
    extract d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
        ax[0], ax[1], ax[2], ax[3], az[0], az[1], az[2], az[3];
    xsyn[0] = measure ax[0]; xsyn[1] = measure ax[1];
    xsyn[2] = measure ax[2]; xsyn[3] = measure ax[3];
    zsyn[0] = measure az[0]; zsyn[1] = measure az[1];
    zsyn[2] = measure az[2]; zsyn[3] = measure az[3];
    #pragma detector xsyn[0]@r xsyn[0]@r-1
    #pragma detector xsyn[1]@r xsyn[1]@r-1
    #pragma detector xsyn[2]@r xsyn[2]@r-1
    #pragma detector xsyn[3]@r xsyn[3]@r-1
    #pragma detector zsyn[0]@r zsyn[0]@r-1
    #pragma detector zsyn[1]@r zsyn[1]@r-1
    #pragma detector zsyn[2]@r zsyn[2]@r-1
    #pragma detector zsyn[3]@r zsyn[3]@r-1
}

// Final data measurements in the X basis. Each X stabilizer is rebuilt from them
// and compared with its last syndrome.
h d[0]; h d[1]; h d[2]; h d[3]; h d[4]; h d[5]; h d[6]; h d[7]; h d[8];
m[0] = measure d[0]; m[1] = measure d[1]; m[2] = measure d[2];
m[3] = measure d[3]; m[4] = measure d[4]; m[5] = measure d[5];
m[6] = measure d[6]; m[7] = measure d[7]; m[8] = measure d[8];
#pragma detector xsyn[0] m[0] m[1] m[3] m[4]
#pragma detector xsyn[1] m[4] m[5] m[7] m[8]
#pragma detector xsyn[2] m[1] m[2]
#pragma detector xsyn[3] m[6] m[7]
#pragma observable 0 m[0] m[3] m[6]

// For the fault-tolerance check (ftqasm check --ft).
#pragma data_qubits d
#pragma code_distance 3

#pragma expect deterministic
#pragma expect qubits 17
#pragma expect gateset h cx
// The hook errors cost one unit of distance. (No `expect ft`: it would fail.)
#pragma expect distance 2
