"""Завантажує моделі озвучення, наголосів і кінця думки, тоді вимовляє пробну фразу (без звуку)."""
import warnings; warnings.filterwarnings('ignore')
from huggingface_hub import snapshot_download
print('  HolosTTS (близько 540 МБ)', flush=True)
snapshot_download('patriotyk/HolosTTS', allow_patterns=['mlx/*'])
print('  smart-turn (близько 9 МБ)', flush=True)
snapshot_download('pipecat-ai/smart-turn-v3', allow_patterns=['smart-turn-v3.2-cpu.onnx'])
print('  наголоси Stanza (близько 190 МБ)', flush=True)
from ukrainian_word_stress import Stressifier
from ipa_uk import ipa
from holos_mlx import HolosTTS
text = ipa(Stressifier()('Привіт, голос готовий.'))
tts = HolosTTS()
assert sum(len(c) for c in tts.stream(text, voice='Speaker_34')) > 10000
print('  голос працює', flush=True)
