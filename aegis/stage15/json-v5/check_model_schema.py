"""One benign schema-compatibility request to the private model. No assessment data."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result

entry = {
    "type":"object",
    "properties":{
        "status":{"type":"string", "enum":["READY"], "minLength":5, "maxLength":5},
        "checks":{"type":"array", "minItems":1, "maxItems":1,
                  "items":{"type":"string", "enum":["OK"]}},
    },
    "required":["status","checks"], "additionalProperties":False,
}
schema = {
    "type":"object", "properties":{"op_1":entry, "op_2":entry},
    "required":["op_1","op_2"], "additionalProperties":False,
}
body = {
    "model":os.getenv("KALIL_QWEN_MODEL","Qwen3-32B"),
    "messages":[{"role":"user","content":
        'Return exactly {"op_1":{"status":"READY","checks":["OK"]},'
        '"op_2":{"status":"READY","checks":["OK"]}}. JSON only.'}],
    "chat_template_kwargs":{"enable_thinking":False},
    "response_format":{"type":"json_schema", "json_schema":{
        "name":"planner_contract_probe", "strict":True, "schema":schema}},
    "temperature":0.2, "max_tokens":128, "stream":False,
}
url = "http://qwen3-inference.kalisec-ai.svc.cluster.local:8080/v1/chat/completions"
request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
    headers={"Content-Type":"application/json","Accept":"application/json"})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
started = time.monotonic()
try:
    with opener.open(request, timeout=120) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("Response too large")
    result = json.loads(raw, object_pairs_hook=unique_object)
    choice = result["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError("Incomplete probe response")
    actual = json.loads(choice["message"]["content"], object_pairs_hook=unique_object)
    expected = {"op_1":{"status":"READY","checks":["OK"]},
                "op_2":{"status":"READY","checks":["OK"]}}
    if actual != expected:
        raise ValueError("Schema probe result did not match required shape")
except urllib.error.HTTPError as ex:
    sys.exit("Schema compatibility probe HTTP %d; Core was not changed." % ex.code)
except Exception as ex:
    sys.exit("Schema compatibility probe failed (%s); Core was not changed." % type(ex).__name__)
print("Schema compatibility probe passed: two required slots, enums and array bounds; %.3fs."
      % (time.monotonic() - started), flush=True)
