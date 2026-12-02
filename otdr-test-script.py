import httpx
import time
headers={"Authorization": "Bearer eyJhbGciOiJSUzI1NiIsImtpZCI6IjgyOTJCQzNDQTI0QjlDRUFDREUyOThFRUNBRUQzMjQ3N0Q5MjIyMzQiLCJ4NXQiOiJncEs4UEtKTG5Pck40cGp1eXUweVIzMlNJalEiLCJ0eXAiOiJhdCtqd3QifQ.eyJpc3MiOiJodHRwOi8vbG9jYWxob3N0OjgwOTAvIiwiZXhwIjoxNzk2MTk0OTk1LCJpYXQiOjE3OTYxOTMxOTUsImF1ZCI6InJ0dS1lMmMzNTEyNS1iOTRmLTRlMWYtODRiMS0zN2RkMTllMmE0YTIiLCJqdGkiOiJmMTUzYzc3ZS1hMDRlLTQ4NTUtOWNjYy0zOTk4MDY0NmQ5ZjciLCJzdWIiOiI3MjBEODc0Mi1ENUIzLTRDOTUtODlGMi1CRjM5ODgwRUU1QkUiLCJuYW1lIjoibG9jYWxhZG1pbiIsIm9pX3Rrbl9pZCI6ImI3YjFiZTY0LTg1NjYtNDA1Yy04NzRiLWQ3ZTM1MTdhYzZmMiJ9.PlUVoB7t4Lch3X4M10Nhtwn5w9DlINgfsyThK8q6u5CHNxN_8EnChd7xiR6i43Pv5lUC4hH_XcPFouZ-MXzb4pc109MxCtWKwd_aeKQVvjaR6rQQfD_L1CUFDHksMVnsCcY39PJ499mVuEN-__cWMYMdr6UToC8rBA_opZjtuL_1SSlHQ8bdr7IJjJmV1nKzGckbYVEqQqFL3H1iDdCI_PbVgx_5S5Sf-BilmHWVuH6Zxlm7NVTyeP6Q9pn5KcsZBTPNJNqgFEd3huwUj4GDCDJYY1U9Io2inJmlTmAIwNLqgyVX_CzNo5AVwxFxbFpl0fLWDLpwOjkYbqaSr5rW0A"}
url="https://192.168.60.104/api"
# response= httpx.get(f"{url}/system/datetime",verify=False,headers=headers) #verify = False because otdr server ssl cannot be verified
# print(response.json())

test_payload = {
    "acquisition": "AdHoc",
    "type": "Otdr",
    "opticalPath": [
        {"port": "1", "serialNumber": "1706019"}
    ],
    "otdrParameters": {
        "autoSettings": False,
        "duration": 15,
        "pulse": 3e-9,
        "wavelength": 1.65e-6,
        "spliceLossThreshold": 0.02,
        "reflectanceThreshold": -75,
        "endOfFiberThreshold": 4,
    },
}

result=httpx.post(url=f"{url}/measurements",headers=headers,json=test_payload,verify=False)
result_id=result.json()

while True:
    print(f"Result ID: {result_id}")
    r=httpx.get(url=f"{url}/results/{result_id}",verify=False,headers=headers)
    print(f"{r.status_code} /  {r.headers.get("content-type")} / {repr(r.text)}")
    time.sleep(1)
