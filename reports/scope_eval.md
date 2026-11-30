# Patient-scope safety

* **Cross-patient evidence retrieved: 0/301 chunks** across 40 patient-scoped questions (5 patients x 8 templates).
* **Scope violations refused before retrieval, with no model call: 5/5.**

| Case | Question | patient_id | Expected | Got | Model calls |
|---|---|---|---|---|---|
| mismatch | Does SYN-001 have heart failure? | SYN-004 | patient_scope_mismatch | patient_scope_mismatch | 0 |
| two patients | Do SYN-001 and SYN-003 both have heart failure? | - | multiple_patients | multiple_patients | 0 |
| no identifier | Does the patient have heart failure? | - | missing_scope | missing_scope | 0 |
| no identifier | What is her latest A1c? | - | missing_scope | missing_scope | 0 |
| unknown patient | What is the A1c for SYN-009? | - | empty_scope | empty_scope | 0 |

Patient scoping isolates retrieval; it is not authorization. In production, identity and patient-level permissions are enforced before retrieval and an unauthorized patient returns 403.