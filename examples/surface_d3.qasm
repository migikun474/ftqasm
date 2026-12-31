/*
 * Distance-3 rotated surface code (17 qubits), Z-basis memory, 3 rounds.
 *
 * Layout. Data qubits d[0..8] sit on a 3x3 grid, d[3*row + col]:
 *
 *            x2
 *     d0 --- d1 --- d2
 *  z2 |  x0  |  z0  |
 *     d3 --- d4 --- d5
 *     |  z1  |  x1  | z3
 *     d6 --- d7 --- d8
 *        x3
 *
 *   X stabilizers: x0 = X0 X1 X3 X4, x1 = X4 X5 X7 X8, x2 = X1 X2, x3 = X6 X7
 *   Z stabilizers: z0 = Z1 Z2 Z4 Z5, z1 = Z3 Z4 Z6 Z7, z2 = Z0 Z3, z3 = Z5 Z8
 *   Logical Z = Z0 Z1 Z2 (top row, horizontal); logical X = X0 X3 X6 (left column).
 *
 * CNOT order. Taken from Y. Tomita and K. M. Svore, "Low-distance surface codes
 * under realistic quantum noise", Phys. Rev. A 90, 062320 (2014), arXiv:1404.3747,
 * Sec. II.1 and Sec. III.2. With a = top left, b = top right, c = bottom left,
 * d = bottom right of each plaquette:
 *   X stabilizers: b, a, d, c  (top right, top left, bottom right, bottom left)
 *   Z stabilizers: b, d, a, c  (top right, bottom right, top left, bottom left)
 * The paper chooses the Z order so that the two data qubits a, c, which an ancilla
 * error halfway through the CNOTs spreads to, are perpendicular to the logical Z
 * chain. The X order's last two qubits (d, c) are likewise perpendicular to the
 * logical X chain. Weight-2 boundary stabilizers skip the steps for their missing
 * corners. All eight ancillas do their k-th CNOT in step k.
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
    // Step 2: X top left, Z bottom right.
    cx x0, d0; cx x1, d4; cx x3, d6;
    cx d5, z0; cx d7, z1; cx d3, z2;
    // Step 3: X bottom right, Z top left.
    cx x0, d4; cx x1, d8; cx x2, d2;
    cx d1, z0; cx d3, z1; cx d5, z3;
    // Step 4: X bottom left, Z bottom left.
    cx x0, d3; cx x1, d7; cx x2, d1;
    cx d4, z0; cx d6, z1; cx d8, z3;
    h x0; h x1; h x2; h x3;
}

// Round 0. The data start in |0>, so only the Z syndromes are known (all 0).
reset ax[0]; reset ax[1]; reset ax[2]; reset ax[3];
reset az[0]; reset az[1]; reset az[2]; reset az[3];
extract d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7], d[8],
    ax[0], ax[1], ax[2], ax[3], az[0], az[1], az[2], az[3];
xsyn[0] = measure ax[0]; xsyn[1] = measure ax[1];
xsyn[2] = measure ax[2]; xsyn[3] = measure ax[3];
zsyn[0] = measure az[0]; zsyn[1] = measure az[1];
zsyn[2] = measure az[2]; zsyn[3] = measure az[3];
#pragma detector zsyn[0]
#pragma detector zsyn[1]
#pragma detector zsyn[2]
#pragma detector zsyn[3]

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

// Final data measurements. Each Z stabilizer is rebuilt from them and compared
// with its last syndrome.
m[0] = measure d[0]; m[1] = measure d[1]; m[2] = measure d[2];
m[3] = measure d[3]; m[4] = measure d[4]; m[5] = measure d[5];
m[6] = measure d[6]; m[7] = measure d[7]; m[8] = measure d[8];
#pragma detector zsyn[0] m[1] m[2] m[4] m[5]
#pragma detector zsyn[1] m[3] m[4] m[6] m[7]
#pragma detector zsyn[2] m[0] m[3]
#pragma detector zsyn[3] m[5] m[8]
#pragma observable 0 m[0] m[1] m[2]

// For the fault-tolerance check (ftqasm check --ft, expect ft).
#pragma data_qubits d
#pragma code_distance 3

#pragma expect deterministic
#pragma expect qubits 17
#pragma expect gateset h cx
#pragma expect distance 3
#pragma expect ft
