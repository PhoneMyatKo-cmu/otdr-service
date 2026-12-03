import httpx
import time
import ssl
headers={"Authorization": "Bearer eyJhbGciOiJSUzI1NiIsImtpZCI6IjgyOTJCQzNDQTI0QjlDRUFDREUyOThFRUNBRUQzMjQ3N0Q5MjIyMzQiLCJ4NXQiOiJncEs4UEtKTG5Pck40cGp1eXUweVIzMlNJalEiLCJ0eXAiOiJhdCtqd3QifQ.eyJpc3MiOiJodHRwOi8vbG9jYWxob3N0OjgwOTAvIiwiZXhwIjoxNzk2MjY5MDAzLCJpYXQiOjE3OTYyNjcyMDMsImF1ZCI6InJ0dS1lMmMzNTEyNS1iOTRmLTRlMWYtODRiMS0zN2RkMTllMmE0YTIiLCJqdGkiOiI5M2JiZDk5OC04Njk0LTQ2YWEtOGI2YS1iMjIxN2E0OTQ3MDciLCJzdWIiOiI3MjBEODc0Mi1ENUIzLTRDOTUtODlGMi1CRjM5ODgwRUU1QkUiLCJuYW1lIjoibG9jYWxhZG1pbiIsIm9pX3Rrbl9pZCI6ImQ0YzA4NGNlLTFiZDAtNGExNC04YjdkLWZhMDUxNGFhOGY3MyJ9.J8PX8dlXLRrXl-L9JL_WbEKbuS-4Gzqm2OqpTyW_E5ki7SaNhfQQhjLO7ucgLdrr_eNgICF2c4CRN3U-W-wZ3AgOooHsWLI7f8g90eMMEHZZYIRbRMZWCQWGKzgGPBV-PBYOYtgAEkJt_1d4KQNAj2HaXBIbr8wO3Hm2hfGaP_vo963xRg1cpEXhneXv4pgbX30wAi5hzezu6J15iHntmUoYmJo1osl2g6gtGBLjy-2l9UhFVJXyYYeGiH4DYEzeLjVLWNUrODLrQtEK5PSO1xrzM_RPV_Upk2hJTwExHzEUDuOcveRIKy74Wqi7B8vVhAA_-QnBddK0hBy0wXR8Kw"}
url="https://192.168.60.104/api"
# response= httpx.get(f"{url}/system/datetime",verify=False,headers=headers) #verify = False because otdr server ssl cannot be verified
# print(response.json())
ssl_context=ssl.create_default_context(cafile="C:\\Users\\phonemyat\\exfo-otder-service\\otdr_kaspersky_root.pem")
ssl_context.check_hostname=False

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
    r=httpx.get(url=f"{url}/results/{result_id}",headers=headers,verify=False)
    print(f"{r.status_code} /  {r.headers.get("content-type")} / {repr(r.text)}")
    time.sleep(1)
