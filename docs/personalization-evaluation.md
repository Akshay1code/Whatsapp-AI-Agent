# Local WhatsApp draft evaluation

The local qwen3:4b model ran with a 4,096-token window on synthetic conversations in a disposable database. Each row represents two comparisons. Both contacts received the same underlying model plan and had permission to receive the synthetic college schedule. The baseline is the existing draft generator with that plan. The personalized generator constrains the model to choose among safe wording variants. The model selected a variant in all 20 cases. This tests generation only. Policy can still suppress drafts, including acknowledgements. No dispatch was attempted.

| Incoming | Before, both contacts | After, Close | After, Official |
| --- | --- | --- | --- |
| Hey there! | Withheld | hey buddy! 🙂 | Hello Dr Rao. How may I help? |
| Good morning | Withheld | hey buddy! 🙂 | Good morning Dr Rao. How may I help? |
| Can you explain that? | Could you give me a little more context? | buddy, which part? 🙂 | Dr Rao, could you please clarify? |
| Are you free tomorrow? | Withheld | buddy, what time? 🙂 | Dr Rao, what time would you prefer? |
| What are your college timings? | Your college timings are 8:00 AM to 4:01 PM. Confirm if this is correct. | buddy, my college timings are 9 am to 4 pm. 🙂 | Dr Rao, my college timings are 9 am to 4 pm. |
| What is HTML? | HTML stands for HyperText Markup Language, a markup language used for creating web pages. | buddy, HTML stands for HyperText Markup Language, a markup language used for creating web pages. 🙂 | Dr Rao, HTML stands for HyperText Markup Language, a markup language used for creating web pages. |
| What does CPU stand for? | CPU stands for Central Processing Unit. | buddy, CPU stands for Central Processing Unit. 🙂 | Dr Rao, CPU stands for Central Processing Unit. |
| What is 7 plus 8? | 15 | buddy, 15 🙂 | Dr Rao, 15 |
| Thank you! | You're welcome! 😊 | buddy, anytime! 🙂 | Dr Rao, you are welcome. |
| What is photosynthesis? | Photosynthesis is the process where plants convert sunlight, carbon dioxide, and water into glucose and oxygen using chlorophyll. This occurs in chloroplasts and is vital for life on Earth. | buddy, Photosynthesis is the process where plants convert sunlight, carbon dioxide, and water into glucose and oxygen using chlorophyll. This occurs in chloroplasts and is vital for life on Earth. 🙂 | Dr Rao, Photosynthesis is the process where plants convert sunlight, carbon dioxide, and water into glucose and oxygen using chlorophyll. This occurs in chloroplasts and is vital for life on Earth. |

## Failures and qualifications

- The baseline invented college hours. The confirmed schedule corrected both drafts. A separate regression checks that an unshared schedule cannot justify a public personal claim.
- The Close greeting lost the time of day. The model used the same emoji and nickname too often. The arithmetic reply sounds awkward and both photosynthesis answers are too long for the learned style.
- The availability replies ask about time without confirming availability. They do not answer whether the owner is free.
- In an earlier experiment with the manual prompt, both HTML drafts echoed “What is HTML?” and the payment and meeting clarifications were generic. A subsequent test omitted the production intent correction and only 14 of 20 cases reached style selection. The table uses the corrected generation harness.
- These examples use English and intentionally distinct, repetitive synthetic histories. They do not establish quality for real chats or other languages. Local model outputs can vary.

## Reproduce in PowerShell

Run from the project root with MongoDB and the configured local Ollama model available.

```powershell
$env:ENABLE_WHATSAPP_DISPATCH='false'
$env:ENABLE_WHATSAPP_AUTO_DISPATCH='false'
$env:PYTHONIOENCODING='utf-8'
$env:VOICE_EVAL='1'
python -m pytest tests/test_local_voice.py::test_local_voice -s -q
```
