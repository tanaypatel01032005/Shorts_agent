"""Builds a tiny random Wan pipeline (a few MB) so the animate agent can be tested on CPU."""
from pathlib import Path


def build(path) -> str:
    path = Path(path)
    if (path / "model_index.json").exists():
        return str(path)
    import torch
    from diffusers import AutoencoderKLWan, FlowMatchEulerDiscreteScheduler, WanPipeline, WanTransformer3DModel
    from transformers import AutoTokenizer, T5EncoderModel

    torch.manual_seed(0)
    pipe = WanPipeline(
        tokenizer=AutoTokenizer.from_pretrained("hf-internal-testing/tiny-random-t5"),
        text_encoder=T5EncoderModel.from_pretrained("hf-internal-testing/tiny-random-t5"),
        vae=AutoencoderKLWan(base_dim=3, z_dim=16, dim_mult=[1, 1, 1, 1], num_res_blocks=1,
                             temperal_downsample=[False, True, True]),
        transformer=WanTransformer3DModel(patch_size=(1, 2, 2), num_attention_heads=2, attention_head_dim=12,
                                          in_channels=16, out_channels=16, text_dim=32, freq_dim=256, ffn_dim=32,
                                          num_layers=2, cross_attn_norm=True, qk_norm="rms_norm_across_heads",
                                          rope_max_seq_len=32),
        scheduler=FlowMatchEulerDiscreteScheduler(shift=7.0),
        expand_timesteps=True,  # like Wan 2.2 TI2V-5B: the same weights also animate a photo
    )
    pipe.save_pretrained(path)
    return str(path)
