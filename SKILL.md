---
name: pdd-product-image-replace
description: Generate reusable Pinduoduo/e-commerce product-image sets from product photos and competitor image packs. Use when configuring a GPT Image-compatible Base URL/key, making a four-view white-background product reference image, generating template-specific replacement prompts, and batch-rendering branded-free product images with parallel jobs, retries, QA contact sheets, and ZIP delivery.
---

# PDD Product Image Replace

Use this skill for a complete product-image replacement workflow. The provided Python script performs the deterministic parts: image API requests, bounded parallelism, retries, hash deduplication, output collection, contact-sheet generation, and ZIP packaging.

## Inputs

Collect before running:

- One or more clean product photos. Use these to create the product identity reference.
- Competitor/template images, as a directory or ZIP files.
- `base_url` and an API key. Never put the key in prompts, logs, manifests, or a committed config file.
- Brand policy: default is to remove all source brand names, logos, watermarks, mascots, badges, product print, and packaging. Do not recreate them.

Put intermediate and output files outside the repository or in `.codex-temp/`; do not commit generated assets unless explicitly requested.

## Workflow

1. Configure secrets for the active shell only:

   ```powershell
   $env:PRODUCT_IMAGE_BASE_URL = 'https://example.com/v1'
   $env:PRODUCT_IMAGE_API_KEY = 'sk-...'
   ```

2. Create the product identity reference from supplied product photos. Call `/images/edits` with all product inputs and write one four-view, pure-white, no-text catalog image. Ensure it preserves the exact material, color, structure, and proportions. Visually inspect it before using it in batch work.

3. Inspect every distinct template image. Build a concise prompt that names: its scene, composition, product placement, visible use case, text/layout areas, and which brand elements to remove. Keep only generic scenes and unbranded visual hierarchy. Do not retain source slogans, logos, mascots, distinctive packaging, or product text.

4. Create `prompts.json`, keyed by the template's SHA-256 hash. Supply a `default` prompt and override only templates that need distinct handling, for example product close-ups, installed-use scenes, material diagrams, or multi-size comparison images. See [prompting.md](references/prompting.md).

5. Run the batch renderer. It sends each template plus the four-view reference to `/images/edits`, calls at most `--workers` requests simultaneously, retries upstream/transient failures, deduplicates identical templates by hash, copies matching results to every output slot, and writes a manifest, contact sheet, and ZIP.

   ```powershell
   python C:\Users\11818\.codex\skills\pdd-product-image-replace\scripts\render_product_set.py `
     --templates 'C:\path\to\templates-or-zips' `
     --product-reference 'C:\path\to\four-view.png' `
     --prompts 'C:\path\to\prompts.json' `
     --output 'C:\path\to\output' `
     --workers 4
   ```

6. Inspect `delivery-contact-sheet.jpg` and sample original-size results. Check product identity, count, product geometry, source-brand removal, readable text, layout clipping, and watermarks. Treat model-generated text as unreliable; rerender a template with a prompt that requests a clean unlabelled panel where necessary.

## Prompt Requirements

Every template prompt must say:

- The template is the composition/scene reference and the product-reference image defines the exact replacement product.
- Replace all product instances with the supplied product while preserving its identity and natural scale/perspective.
- Remove source branding and branding-associated graphical elements.
- Do not add any text, logo, watermark, mascot, badge, packaging, or extra products.
- Preserve generic scene context and non-branded layout only where it remains accurate for the product.

Use prompts that are specific to the template rather than a one-size-fits-all description. Never claim functional specifications that are not established by the product evidence.

## API Contract

The script expects an OpenAI-compatible endpoint at `<base_url>/images/edits`, accepts repeated `image` fields, and supports response `data[0].url` or `data[0].b64_json`. It adds `X-Workshop-Save: true` only when `--workshop-save` is used.

Run `--help` before using a new provider. Use a single worker first when diagnosing a provider, then raise to 3-4 after a successful sample. Do not exceed the provider's rate/concurrency limit.
