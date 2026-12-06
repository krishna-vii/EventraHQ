"""Enable this laptop's AI and labelled sample discovery; preserve saved secrets."""
from supabase_setup import save_env

save_env({"LOCAL_MOCK_DATA": "true", "INFERENCE_PROVIDER": "ollama",
          "INFERENCE_BASE_URL": "http://127.0.0.1:11434", "INFERENCE_MODEL": "qwen3.5:4b"})
print("Local sample catalogue enabled. AI uses this laptop's Ollama. Saved Supabase settings preserved.")
