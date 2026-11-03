%dw 2.0
output application/java
---
{
  Items: vars.jobBatch map (job) -> {
    ChartName: (job.chart_name default p('sync.chart')),
    AccountNumber: job.account_pattern
  }
}
