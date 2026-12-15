# DeskRelay API contract (frozen 1:55 PT; additive changes only)
FastAPI serves static front end from /static (index.html at /).
Personas: maya (Northstar analyst), ben (Northstar analyst), omar (Meridian analyst). Header `X-User: maya|ben|omar` selects user (demo auth).

GET  /api/health            -> {"status":"ok","memory":"ok|offline"}
GET  /api/users             -> [{"id":"maya","name":"Maya Chen","org":"Northstar","role":"Analyst","avatar":"MC"}, ...]
GET  /api/models            -> {"default":"gpt-4o-mini","models":["gpt-4o-mini", ...]}
POST /api/chat              body {"message":str,"model":str?,"session_id":str?}
     -> text/event-stream. events:
        event: evidence  data {"memory_state":"ok|empty|offline","cards":[{"dataset":"public_filings|northstar_brain|meridian_brain|<user>_private","source":str,"snippet":str,"text":str?,"record_id":str?}]}   (text: the whole evidence text the snippet is cut from)
        event: token     data {"t":str}
        event: done      data {"answer":str,"timing":{"recall_s":float,"answer_s":float},"capex":{"core_m":60,"pilot_m":20,"total_m":80}?}
        event: error     data {"message":str}
GET  /api/tickets/R-17      -> {"id":"R-17","title":str,"status":"open|approved","proposed_total_m":100,"corrected_total_m":80?,"notes":str}
POST /api/corrections       body {"ticket_id":"R-17","text":str,"share":"org|private"}
     -> 202 {"record_id":str,"status":"indexing","visible_to":"Northstar analysts"}
GET  /api/corrections/{record_id} -> {"record_id":str,"status":"indexing|remembered|failed","error":str?}
POST /api/corrections/{record_id}/retry -> 202 same as above (idempotent; never duplicates ticket action)
Errors: JSON {"detail":str}; never leak stack traces or keys.
