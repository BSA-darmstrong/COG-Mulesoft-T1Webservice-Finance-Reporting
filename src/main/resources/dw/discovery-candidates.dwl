%dw 2.0
output application/java
// Chart account mask is NN-NNNNN-NNNN-NNN.  Only job-level wildcard patterns
// (for example **-10747-****-***) are candidates; generic patterns are not jobs.
var records = vars.pageItems default []
fun jobCode(value) = do {
  var a = ((value default "") as String) splitBy "-"
  ---
  if (sizeOf(a) == 4 and a[0] == "**" and a[1] matches /^[0-9]{5}$/ and a[2] == "****" and a[3] == "***") a[1] else null
}
---
(records filter (r) -> jobCode(r.AccountNumberExternal) != null)
    map (r) -> {
       run_id: vars.runId,
       chart_name: p('sync.chart'),
       job_number: jobCode(r.AccountNumberExternal),
       account_pattern: r.AccountNumberExternal,
       status_hint: (r.Status default vars.recordStatus) as String
    }
