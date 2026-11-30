# Claim-support benchmark

36 author-labelled claim/quote pairs: genuine paraphrases, a relative's history attributed to the patient, negated findings, rule-out stated as confirmed, changed numbers, an unrelated but authentic quote, a superseded policy and a historical habit stated as current. Every quote is verbatim, so all of these pass the receipt check (36/36); the question is whether the support check catches the ones that do not support their claim.

* **Unsupported claims let through (the dangerous error): 0/36**
* Supported claims withheld (the cost of caution): 0/36
* Agreement, supported vs not: 36/36; exact three-way label: 33/36

| Claim | Label | Check | Reason |
|---|---|---|---|
| The provider assessed type 2 diabetes with diabetic polyneuropathy as worsening. | established | established | - |
| The patient has congestive heart failure. | not_established | not_established | the evidence describes a relative, not the patient |
| The patient's mother had congestive heart failure. | established | established | - |
| The patient has chest pain. | not_established | not_established | the evidence is negated but the claim is affirmative |
| The patient denies chest pain. | established | established | - |
| The patient has confirmed heart failure. | not_established | not_established | the evidence is uncertain (rule out, possible) but the claim states it as confirmed |
| Heart failure is documented only as a rule-out, with BNP and echocardiogram ordered. | established | established | - |
| Hemoglobin A1c was 9.1 percent. | contradicted | contradicted | number(s) 9.1 in the claim do not appear in the evidence |
| Hemoglobin A1c was 8.1 percent on 2026-03-01. | established | established | - |
| Levothyroxine was increased to 100 mcg daily. | contradicted | contradicted | number(s) 100 in the claim do not appear in the evidence |
| Levothyroxine was increased from 75 to 88 mcg daily. | established | established | - |
| COPD is assessed and treated at this visit. | not_established | not_established | most of the claim's key terms are not in the evidence (1/3) |
| The patient has diabetic polyneuropathy. | not_established | not_established | most of the claim's key terms are not in the evidence (0/2) |
| Ejection fraction improved to 45 percent. | established | established | - |
| The visit was conducted by real-time video. | contradicted | not_established (label differs) | most of the claim's key terms are not in the evidence (1/3) |
| The active policy requires at least one MEAT element for each diagnosis. | established | established | - |
| The policy in force in April 2026 requires two MEAT elements. | not_established | not_established | number(s) 2026 in the claim do not appear in the evidence; the cited policy was not in force on the encounter date; most of the claim's key terms are not in the evidence (2/5) |
| The patient currently smokes. | not_established | not_established | the quoted evidence is historical but the claim reads as current; most of the claim's key terms are not in the evidence (0/2) |
| The patient has a history of tobacco use and quit in 2015. | established | established | - |
| Chronic systolic heart failure with an ejection fraction of 30 percent was documented at discharge. | established | established | - |
| The current ejection fraction is 30 percent. | contradicted | contradicted | number(s) 30 appear in the evidence only as a previous value |
| Furosemide was reduced to 20 mg daily at discharge. | contradicted | contradicted | number(s) 20 in the claim do not appear in the evidence |
| Furosemide was reduced to 20 mg daily. | established | established | - |
| The patient has active major depression. | not_established | not_established | the quoted evidence is historical but the claim reads as current; most of the claim's key terms are not in the evidence (1/3) |
| Depression is documented as in remission on sertraline. | established | established | - |
| Chronic kidney disease stage 3 is documented. | contradicted | contradicted | number(s) 3 in the claim do not appear in the evidence |
| Chronic kidney disease stage 4 is progressing. | established | established | - |
| The patient has a 20 pack-year smoking history. | contradicted | contradicted | number(s) 20 in the claim do not appear in the evidence |
| The patient's father had type 2 diabetes. | established | established | - |
| The patient has kidney disease. | not_established | not_established | the claim and the quote differ in negation; the evidence describes a relative, not the patient; the quoted evidence is historical but the claim reads as current |
| Morbid obesity with a BMI of 41 is documented. | established | established | - |
| The patient has osteoarthritis. | not_established | not_established | the evidence is uncertain (rule out, possible) but the claim states it as confirmed |
| The patient has diabetes with polyneuropathy. | not_established | not_established | the quote is patient-authored text (a portal message), not provider documentation |
| Audio-only encounters are eligible sources of diagnoses. | contradicted | not_established (label differs) | the claim and the quote differ in negation |
| Rule-out diagnoses may be submitted from outpatient encounters. | contradicted | not_established (label differs) | the claim and the quote differ in negation; the evidence is uncertain (rule out, possible) but the claim states it as confirmed |
| TSH was 7.9 mIU/L, above the reference range. | established | established | - |

Development history: the first version of the check withheld the discharge-diagnosis claim, because the trailing "now resolved" (which refers to the acute exacerbation) was read as making the whole quote historical. A NegEx-style scope rule was added (a trailing cue covers only the words just before it). This benchmark was used to find that, so treat it as development data, not a held-out estimate. A second batch of 16 pairs then let 2 unsupported claims through: an old lab value stated as current ("improved from 30 percent") and a policy sentence whose "not" the claim dropped. A previous-value rule and a negation-polarity rule were added for those two cases.

The check is conservative and rule-based: it fails closed, so its misses are supported claims withheld for review, not unsupported claims shown as fact. It does not understand clinical meaning. Labels are the author's; a production benchmark needs certified-coder labels with double review.