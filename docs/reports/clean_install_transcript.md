# Clean-Venv Wheel Install Verification Transcript

- Artifact: `clashbolt-0.2.0-py3-none-any.whl`
- Mode: Clean `venv` + built `frontend/dist` + `CLASHBOLT_ACCESS_MODE=private`

```json
{
  "status": "CLEAN_INSTALL_VERIFIED",
  "steps": [
    {
      "status": "ok",
      "step": "install_wheel_and_pip_check"
    },
    {
      "status": "ok",
      "step": "health_and_ready"
    },
    {
      "status": "ok",
      "step": "ui_and_csp_headers"
    },
    {
      "http_status": 401,
      "step": "refuse_unauthenticated"
    },
    {
      "run_id": "3161203b-028d-440e-b98b-365b1c04cd93",
      "step": "authenticated_experiment_flow",
      "verdict": "FAIL"
    }
  ],
  "wheel": "clashbolt-0.2.0-py3-none-any.whl"
}
```
