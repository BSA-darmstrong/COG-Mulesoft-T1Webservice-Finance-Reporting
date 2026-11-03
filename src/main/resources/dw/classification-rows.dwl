%dw 2.0
output application/java
---
vars.pageItems map (item) -> {
  run_id: vars.runId,
  selection_type: (item.SelectionType default p('sync.selectionType')) as String,
  selection_code: (item.SelectionCode default "") as String,
  status: (item.Status default vars.recordStatus) as String,
  description: (item.Description default "") as String,
  full_description: (item.FullDescription default "") as String
}
