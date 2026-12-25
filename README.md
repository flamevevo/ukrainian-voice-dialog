# Ukrainian Voice Dialog

Голосовий діалог українською для Claude Code на Mac: говориш, чуєш відповідь і можеш перебити її будь-коли.

*Hands-free Ukrainian voice conversation for Claude Code on Apple silicon Macs. Speech recognition, turn detection and speech synthesis run locally.*

> Неофіційне доповнення. Воно не створене, не схвалене й не підтримується компанією Anthropic. Claude і Claude Code – торговельні марки Anthropic.

## Навіщо це

У звичному голосовому режимі з людиною розмовляє окремий голосовий агент, а вже він переказує завдання Claude Code і переказує відповіді назад. Дорогою щось губиться або спотворюється.

Тут посередника немає. Ти просто диктуєш текст, він іде промптом у ту саму сесію Claude Code, а її відповідь читається вголос. Це та сама сесія з усіма її можливостями, лише замість клавіатури й екрана – голос.

## Як це працює

- Розпізнавання мови, визначення кінця думки й озвучення працюють на самому Mac.
- Звук нікуди не надсилається. Текст розмови йде в Claude так само, як набраний у звичайній сесії, через твій власний вхід у Claude Code.
- Це мод (плагін із hooks) для звичайного Claude Code: сама програма не змінюється, паролі й токени мод не читає.
- Глушіння луни дає змогу говорити через динаміки, без навушників.

## Що потрібно

Перевірено на MacBook з M1 Pro і M3 Max.

- Mac з процесором Apple (M1 або новіший), macOS 15 або новіша, 8 ГБ вільного місця.
- Програма Claude, у якій виконано вхід.
- Інструменти Apple: `xcode-select --install`.
- Python 3.13: з python.org або `brew install python@3.13`.

## Встановлення через Claude

Завантаж репозиторій (Code → Download ZIP), відкрий папку в Claude (вкладка Code) і напиши: «Встанови це за інструкцією». Він прочитає [CLAUDE.md](CLAUDE.md), спитає дозволу і зробить решту.

## Встановлення вручну

```bash
git clone https://github.com/flamevevo/ukrainian-voice-dialog.git
bash ukrainian-voice-dialog/install.sh
```

Установник завантажує бібліотеки та близько 1,2 ГБ моделей. Якщо він зупинився, усунь названу причину і запусти ще раз: зроблене не повторюється.

Потім перезапусти Claude. macOS один раз спитає дозвіл на мікрофон.

## Керування

- Почати: кнопка «Голосова розмова» над полем вводу або `/golos`. Дві короткі ноти означають, що мікрофон уже слухає.
- У щойно відкритій сесії кнопки ще немає: програма запускає сесію лише з першим повідомленням. Надішли `/golos` першим повідомленням.
- Перебити: просто заговорити. «Стоп» обриває відповідь.
- Почути ще раз: кнопка «Повтори» або слово «повтори». Останню відповідь прочитано з пам'яті, до Claude нічого не надсилається.
- Тиша: «Вимкнути звук» і «Вимкнути мікрофон» працюють окремо, тож можна лишити щось одне або вимкнути обидва. «Повтори» читає вголос навіть із вимкненим звуком.
- Голос: `/golos 7` (основний) або `/golos 5`.
- Завершити: кнопка «Завершити» або ще раз `/golos`.

## Робочий комп'ютер

Організація може забороняти доповнення Claude або встановлення програм. Якщо кнопка не з'явилася, причина може бути в цьому, і питати треба адміністратора.

## Видалення

`bash uninstall.sh`. Моделі лишаються тут: `~/.cache/huggingface/hub`, `~/Library/Caches/stanza`, `~/Library/Application Support/FluidAudio`.

## Чужі моделі та бібліотеки

У репозиторії їх немає: установник завантажує їх із джерел авторів, і діють ліцензії авторів.

| Що | Для чого | Ліцензія |
| --- | --- | --- |
| [HolosTTS](https://huggingface.co/patriotyk/HolosTTS) | озвучення | MIT |
| [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) від NVIDIA, [версія CoreML](https://huggingface.co/FluidInference/parakeet-tdt-0.6b-v3-coreml) | розпізнавання мови | CC BY 4.0 |
| [Silero VAD, версія CoreML](https://huggingface.co/FluidInference/silero-vad-coreml) | виявлення голосу | MIT |
| [smart-turn v3](https://huggingface.co/pipecat-ai/smart-turn-v3) | кінець думки | BSD-2-Clause |
| [FluidAudio](https://github.com/FluidInference/FluidAudio) | запуск розпізнавання | Apache-2.0 |
| [Stanza](https://huggingface.co/stanfordnlp/stanza-uk) | граматика для наголосів | Apache-2.0 |
| [ukrainian-word-stress](https://github.com/patriotyk/ukrainian-word-stress), [ukrainian-accentor](https://github.com/egorsmkv/ukrainian-accentor), [ipa-uk](https://github.com/patriotyk/ipa-uk) | наголоси й фонеми | MIT |

## Ліцензія

[MIT](LICENSE) – на код цього репозиторію. На чужі моделі й бібліотеки діють їхні ліцензії з таблиці вище.
