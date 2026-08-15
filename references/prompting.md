# Prompt Recipes

`default` applies to most generic e-commerce templates:

```text
Use the first input image only as the composition, scene, lighting, camera angle, and generic layout reference. Use the second input image as the exact identity reference for our product. Replace every product or product fragment in the first image with the exact product from the second image. Preserve our product's materials, colors, proportions, structure, and physically plausible scale and perspective.

Remove all source-brand material: logos, brand names, slogans, watermarks, mascots, badges, product print, distinctive packaging, and promotional icons. Do not recreate them. Preserve only generic background context and unbranded visual hierarchy that remains accurate. If a branded or claim-heavy text region exists, turn it into a clean blank panel in the same layout rather than generating text.

No new text, logo, watermark, mascot, badge, packaging, extra products, deformed objects, or changed product colors. High-quality photorealistic e-commerce image.
```

Use an override for an installation/use-case template:

```text
Preserve the realistic installation scene and action from the first image, but replace every product instance with the exact product from the second image. Keep hands only when needed to demonstrate generic use and make the contact physically plausible. Remove all source branding and leave claim banners clean and blank. Do not imply performance, load, temperature, safety, compatibility, or other specifications that are not established by the supplied product reference.
```

Use an override for material/detail diagrams:

```text
Rebuild the first image as a clean product-material visual using the exact replacement product from the second image. Preserve only the generic material-view composition. Remove all labels, logos, arrows, text, dimensions, proprietary diagrams, and source-specific design language. Show accurate product surfaces and layers without new claims or text.
```
