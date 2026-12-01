# Input: one native suricatasc ruleset-stats reply. Output: counters only.
def counter: type == "number" and . >= 0 and . == floor;
if length != 1 then error("expected one ruleset-stats reply") else .[0] end
| if .return != "OK" or (.message | type != "array" or length == 0) then
    error("ruleset stats unavailable")
  else .message end
| if all(.[]; type == "object" and
    ([.rules_loaded, .rules_failed, .rules_skipped] | all(.[]; counter))) then .
  else error("invalid ruleset counters") end
| {engines:length, loaded:(map(.rules_loaded)|add), failed:(map(.rules_failed)|add),
   skipped:(map(.rules_skipped)|add), emptyEngines:(map(select(.rules_loaded == 0))|length)}
| . + {status:(if .emptyEngines > 0 then "empty"
               elif .failed > 0 or .skipped > 0 then "partial"
               else "loaded" end)}
