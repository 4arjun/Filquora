# Synthetic benchmark

Native baseline · pypdf 7.1.1 · complete

Acceptance checks · native transcript passed, evaluator control passed

The control scores measure deliberately introduced errors in a prediction file. Real filings have no reviewed annotations.

## Native PDF transcript

| Metric | Implementation | Run | Count |
|---|---|---|---|
| document_success | implemented | measured | 1/1 |
| character_error_rate | implemented | measured | 0/49 |
| word_error_rate | implemented | measured | 0/6 |
| page_detection_recall | NOT IMPLEMENTED | not_run | — |
| region_detection_recall | NOT IMPLEMENTED | not_run | — |
| ocr_character_error_rate | NOT IMPLEMENTED | not_run | — |
| ocr_word_error_rate | NOT IMPLEMENTED | not_run | — |
| provenance_polygon_correctness | NOT IMPLEMENTED | not_run | — |
| grits_topology | NOT IMPLEMENTED | not_run | — |
| header_association | NOT IMPLEMENTED | not_run | — |
| continuation_accuracy | NOT IMPLEMENTED | not_run | — |
| missing_table_rate | NOT IMPLEMENTED | not_run | — |

## Independent scorer control

| Metric | Implementation | Run | Count |
|---|---|---|---|
| numeric_exact | implemented | measured | 1/3 |
| digit_sequence_exact | implemented | measured | 2/3 |
| sign_accuracy | implemented | measured | 1/3 |
| entity_accuracy | implemented | measured | 2/3 |
| period_accuracy | implemented | measured | 1/3 |
| unit_accuracy | implemented | measured | 2/3 |
| currency_accuracy | implemented | measured | 2/3 |
| missing_fact_rate | implemented | measured | 1/3 |
| correct_abstention | implemented | measured | 1/1 |
