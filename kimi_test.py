import requests

url = "https://integrate.api.nvidia.com/v1/chat/completions"

headers = {
    "Authorization": "Bearer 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",
    "Content-Type": "application/json"
}

payload = {
    "model": "moonshotai/kimi-k2.6",
    "messages": [
        {"role": "user", "content": "Hello Kimi!"}
    ]
}

response = requests.post(url, headers=headers, json=payload)
print(response.json())
