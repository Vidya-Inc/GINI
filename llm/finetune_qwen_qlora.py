"""Free QLoRA fine-tuning script for GINI on Google Colab / Kaggle (T4 16GB GPU).

Base model: Qwen/Qwen2.5-1.5B-Instruct (Apache-2.0, ~1 GB quantized GGUF).
Requires: transformers, datasets, peft, trl, bitsandbytes, accelerate, torch.
"""
import argparse
import os
import subprocess
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fine-tune GINI with 4-bit QLoRA (free tier GPU).")
    p.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    p.add_argument("--train-file", default="llm/dataset/prepared/train.jsonl")
    p.add_argument("--val-file", default="llm/dataset/prepared/val.jsonl")
    p.add_argument("--output-dir", default="outputs/gini-1.5b-lora")
    p.add_argument("--merged-dir", default="outputs/gini-1.5b-merged")
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--grad-accum", type=int, default=4)
    p.add_argument("--max-seq-len", type=int, default=1024)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--lora-alpha", type=int, default=32)
    p.add_argument("--export-gguf", action="store_true",
                   help="Convert merged model to Q4_K_M GGUF using local llama.cpp checkout")
    p.add_argument("--llama-cpp-dir", default="llama.cpp")
    p.add_argument("--push-to-hub", default="",
                   help="Optional Hugging Face repo id (e.g. username/gini-1.5b)")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    import torch
    from datasets import load_dataset
    from peft import AutoPeftModelForCausalLM, LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import SFTConfig, SFTTrainer

    bnb_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_config,
        device_map="auto",
        trust_remote_code=True,
    )
    model.config.use_cache = False

    data_files = {"train": args.train_file}
    if Path(args.val_file).exists() and Path(args.val_file).stat().st_size > 0:
        data_files["validation"] = args.val_file
    dataset = load_dataset("json", data_files=data_files)

    def format_row(example):
        return {
            "text": tokenizer.apply_chat_template(
                example["messages"], tokenize=False, add_generation_prompt=False
            )
        }

    dataset = dataset.map(format_row)

    lora_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
    )

    train_cfg = SFTConfig(
        output_dir=args.output_dir,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.05,
        logging_steps=5,
        save_strategy="epoch",
        eval_strategy="epoch" if "validation" in dataset else "no",
        fp16=True,
        optim="paged_adamw_8bit",
        max_seq_length=args.max_seq_len,
        dataset_text_field="text",
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        args=train_cfg,
        train_dataset=dataset["train"],
        eval_dataset=dataset.get("validation"),
        peft_config=lora_config,
        processing_class=tokenizer,
    )
    trainer.train()
    trainer.save_model(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)

    # Merge LoRA adapter into standalone FP16 weights for GGUF export
    del model, trainer
    torch.cuda.empty_cache()

    merged_path = Path(args.merged_dir)
    merged_path.mkdir(parents=True, exist_ok=True)
    peft_model = AutoPeftModelForCausalLM.from_pretrained(
        args.output_dir, torch_dtype=torch.float16, device_map="auto"
    )
    merged = peft_model.merge_and_unload()
    merged.save_pretrained(merged_path, safe_serialization=True)
    tokenizer.save_pretrained(merged_path)
    print(f"Saved merged model -> {merged_path}")

    if args.export_gguf:
        llama_dir = Path(args.llama_cpp_dir)
        f16_gguf = merged_path.parent / "gini-1.5b-f16.gguf"
        q4_gguf = merged_path.parent / "gini-1.5b-q4_k_m.gguf"
        subprocess.check_call([
            "python", str(llama_dir / "convert_hf_to_gguf.py"),
            str(merged_path), "--outfile", str(f16_gguf), "--outtype", "f16",
        ])
        quant_bin = llama_dir / "build" / "bin" / "llama-quantize"
        if not quant_bin.exists():
            quant_bin = llama_dir / "llama-quantize"
        subprocess.check_call([str(quant_bin), str(f16_gguf), str(q4_gguf), "Q4_K_M"])
        print(f"Exported quantized GGUF -> {q4_gguf}")

    if args.push_to_hub:
        token = os.environ.get("HF_TOKEN")
        merged.push_to_hub(args.push_to_hub, token=token)
        tokenizer.push_to_hub(args.push_to_hub, token=token)
        print(f"Pushed merged model to Hugging Face Hub: {args.push_to_hub}")


if __name__ == "__main__":
    main()
