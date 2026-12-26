"""Create a deterministic NIVO lifecycle artifact: idle → wake → three intents."""
from pathlib import Path
import numpy as np

FS, CHANNELS = 250, 6
rng = np.random.default_rng(42)

def block(seconds: int, frequency: float, noise: float = .25) -> np.ndarray:
    t=np.arange(int(FS*seconds))/FS
    wave=3*np.sin(2*np.pi*frequency*t)[:,None]
    return (np.repeat(wave,CHANNELS,axis=1)+rng.normal(0,noise,(len(t),CHANNELS))).astype(np.float32)

artifact=np.vstack([block(5,5),block(3,15,.15),block(4,22),block(4,12),block(4,4)])
target=Path("data/mock_signals/example.npy"); target.parent.mkdir(parents=True,exist_ok=True)
np.save(target,artifact)
print(f"Saved {target}: {artifact.shape}; idle 0–5s, wake 5–8s, SEARCH 8–12s, NEXT 12–16s, CANCEL 16–20s")
