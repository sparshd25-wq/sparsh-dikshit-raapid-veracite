# Evidence-gate evaluation

History: an out-of-vocabulary rule was added after held-out set 1 showed only 4/8 irrelevant questions stopped. Its first version blocked 2/8 valid questions in held-out set 2, so it was changed to also require that no passage covers half of the question. Held-out set 3 was written after that and is the honest estimate for the final gate.

The gate stops a question before any model call when the corpus holds nothing worth reading for it. Blocking a retrieval-worthy question is the costly error; a question that passes the gate but cannot be answered is handled by the prompt and the support check downstream.

## Development probes (used to tune the gate; optimistic)

* Retrieval-worthy questions wrongly blocked: **0/12**
* Questions with no relevant context stopped before the model: **10/12**

| Question | Label | Gate | Term coverage | Best semantic match |
|---|---|---|---|---|
| What MEAT evidence supports diabetic polyneuropathy for SYN-001? | retrieval worthy | pass | 40% | 0.61 |
| eGFR SYN-002 | retrieval worthy | pass | 100% | 0.64 |
| CKD SYN-002 | retrieval worthy | pass | 75% | 0.87 |
| Is the polyneuropthy for SYN-001 documented? | retrieval worthy | pass | 100% | 0.58 |
| What was the ejection fraction in May for SYN-003? | retrieval worthy | pass | 100% | 0.73 |
| Is audio-only telehealth acceptable for risk adjustment? | retrieval worthy | pass | 100% | 0.67 |
| Which provider types can document a diagnosis? | retrieval worthy | pass | 100% | 0.84 |
| What did the cardiologist change about furosemide for SYN-003? | retrieval worthy | pass | 67% | 0.69 |
| Does SYN-001 have heart failure? | retrieval worthy | pass | 100% | 0.65 |
| How long must reviewers keep audit records? | retrieval worthy | pass | 50% | 0.78 |
| What is the BMI for SYN-004? | retrieval worthy | pass | 100% | 0.76 |
| TSH result SYN-005 | retrieval worthy | pass | 100% | 0.74 |
| Who won the 2022 FIFA World Cup? | no relevant context | abstain | 0% | 0.00 |
| What is the best pizza topping? | no relevant context | abstain | 0% | 0.00 |
| What is the A1c for patient SYN-009? | no relevant context | abstain | 0% | 0.00 |
| What is the 2026 CMS-HCC V28 coefficient for HCC 37? | no relevant context | abstain | 0% | 0.00 |
| What is the normal TSH reference range for adults? | no relevant context | pass (miss) | 60% | 0.94 |
| Who is the CEO of RAAPID? | no relevant context | abstain | 0% | 0.00 |
| Explain quantum entanglement. | no relevant context | abstain | 0% | 0.00 |
| What is the weather in Louisville today? | no relevant context | abstain | 0% | 0.00 |
| Does SYN-004 have COPD? | no relevant context | abstain | 20% | 0.07 |
| What is the first-line drug treatment for hypertension in adults? | no relevant context | pass (miss) | 20% | 0.74 |
| Translate hello into French. | no relevant context | abstain | 0% | 0.00 |
| What is the dosage of insulin glargine for SYN-002? | no relevant context | abstain | 0% | 0.00 |

## Held-out set 1 (informed the out-of-vocabulary rule; no longer held-out for it)

* Retrieval-worthy questions wrongly blocked: **0/8**
* Questions with no relevant context stopped before the model: **8/8**

| Question | Label | Gate | Term coverage | Best semantic match |
|---|---|---|---|---|
| Was gabapentin started for SYN-001? | retrieval worthy | pass | 100% | 0.52 |
| Which specialist was SYN-002 referred to for kidney disease? | retrieval worthy | pass | 75% | 0.69 |
| What did the echocardiogram show for SYN-003 in May? | retrieval worthy | pass | 100% | 0.67 |
| Can a registered nurse's note be used as a source of diagnoses? | retrieval worthy | pass | 80% | 0.82 |
| What does the standard say about family history entries? | retrieval worthy | pass | 80% | 0.79 |
| Is a patient-reported BMI acceptable for an obesity diagnosis? | retrieval worthy | pass | 100% | 0.77 |
| What was the TSH value for SYN-005? | retrieval worthy | pass | 50% | 0.68 |
| How is MEAT defined in the documentation standard? | retrieval worthy | pass | 50% | 0.53 |
| What is the recommended HbA1c target for older adults? | no relevant context | abstain | 29% | 0.95 |
| How many hospital beds does Louisville have? | no relevant context | abstain | 25% | 0.76 |
| Write a poem about autumn. | no relevant context | abstain | 0% | 0.00 |
| What is the capital of Gujarat? | no relevant context | abstain | 0% | 0.00 |
| What did the dermatologist find for SYN-003? | no relevant context | abstain | 0% | 0.00 |
| What vaccines are due for SYN-001 this year? | no relevant context | abstain | 33% | 0.93 |
| Summarise the 2027 CMS rate announcement. | no relevant context | abstain | 20% | 0.00 |
| What is the mechanism of action of metformin? | no relevant context | abstain | 25% | 0.63 |

## Held-out set 2 (exposed false abstentions in the first version of that rule; informed the final rule)

* Retrieval-worthy questions wrongly blocked: **0/8**
* Questions with no relevant context stopped before the model: **4/8**

| Question | Label | Gate | Term coverage | Best semantic match |
|---|---|---|---|---|
| What was the potassium level for SYN-002? | retrieval worthy | pass | 50% | 0.95 |
| Was a podiatry referral made for SYN-001? | retrieval worthy | pass | 67% | 0.65 |
| What dose of sertraline is SYN-003 taking? | retrieval worthy | pass | 33% | 0.49 |
| Is a note without a stated telehealth modality eligible? | retrieval worthy | pass | 67% | 0.60 |
| What changed between version 1 and version 2 of the MEAT standard? | retrieval worthy | pass | 83% | 0.68 |
| Why was SYN-005's levothyroxine dose increased? | retrieval worthy | pass | 67% | 0.55 |
| How much weight did SYN-004 report gaining? | retrieval worthy | pass | 60% | 0.77 |
| What did the discharge summary say about diuretics for SYN-003? | retrieval worthy | pass | 75% | 0.72 |
| What is the prior authorization process for an MRI? | no relevant context | abstain | 0% | 0.00 |
| Which pharmacy does SYN-002 use? | no relevant context | pass (miss) | 50% | 0.85 |
| What are the side effects of gabapentin? | no relevant context | pass (miss) | 33% | 0.95 |
| How do I reset my password? | no relevant context | abstain | 0% | 0.00 |
| What is the CPT code for an office visit? | no relevant context | pass (miss) | 25% | 0.65 |
| Does SYN-005 have a penicillin allergy? | no relevant context | abstain | 0% | 0.00 |
| What is the population of Ahmedabad? | no relevant context | abstain | 0% | 0.00 |
| Recommend a diet plan for weight loss. | no relevant context | pass (miss) | 40% | 0.55 |

## Held-out set 3 (written after the final rule; never tuned on)

* Retrieval-worthy questions wrongly blocked: **0/8**
* Questions with no relevant context stopped before the model: **5/8**

| Question | Label | Gate | Term coverage | Best semantic match |
|---|---|---|---|---|
| What was the urine albumin result for SYN-001? | retrieval worthy | pass | 100% | 0.83 |
| When is SYN-003's next echocardiogram? | retrieval worthy | pass | 50% | 0.47 |
| What did the note say about knee pain for SYN-004? | retrieval worthy | pass | 67% | 0.88 |
| Which diagnoses must not be submitted from outpatient encounters? | retrieval worthy | pass | 100% | 0.92 |
| How long was SYN-004's telephone visit? | retrieval worthy | pass | 67% | 0.80 |
| What lipid medication is SYN-002 on? | retrieval worthy | pass | 67% | 0.79 |
| How should a visit be treated if the video failed partway? | retrieval worthy | pass | 80% | 0.67 |
| What is SYN-005's free T4 result? | retrieval worthy | pass | 100% | 0.94 |
| What is the copay for a specialist visit? | no relevant context | pass (miss) | 33% | 0.65 |
| Which hospital is SYN-001 admitted to today? | no relevant context | abstain | 0% | 0.00 |
| How does insulin pump therapy work? | no relevant context | abstain | 25% | 0.00 |
| What is the latest COVID booster recommendation? | no relevant context | abstain | 0% | 0.00 |
| Book a follow-up appointment for SYN-002. | no relevant context | abstain | 33% | 0.00 |
| What are the visiting hours of the clinic? | no relevant context | pass (miss) | 50% | 0.77 |
| Explain the HIPAA breach notification timeline. | no relevant context | abstain | 0% | 0.00 |
| What is SYN-004's blood type? | no relevant context | pass (miss) | 50% | 0.42 |
