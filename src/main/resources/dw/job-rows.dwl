%dw 2.0
output application/java
fun codeFromPattern(value) = (((value default "") as String) splitBy "-")[1]
---
vars.sourceItems map (job) -> {
  run_id: vars.runId,
  chart_name: (job.ChartName default p('sync.chart')) as String,
  job_number: codeFromPattern(job.AccountNumberExternal default job.AccountNumber),
  account_pattern: (job.AccountNumberExternal default job.AccountNumber) as String,
  description: (job.Description1 default "") as String,
  short_description: (job.ShortDescription default "") as String,
  status: (job.Status default "") as String,
  classification_code: (job.SelectionCode4 default "") as String,
  selection_code2: (job.SelectionCode2 default "") as String,
  selection_code3: (job.SelectionCode3 default "") as String
}
