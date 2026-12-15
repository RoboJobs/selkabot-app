"""Single-image PhotoMaker V1 CLIP vision encoder in native TTNN.

Implements the upstream CLIP ViT-L/14-shaped encoder from its loaded weights.
All transformer/MLP/projection arithmetic runs on device; patch rearrangement,
pixel normalization, and the small prompt-token fusion remain on the host.
Validate against the exact PyTorch weights before using cached identity vectors.
"""

import math

import torch
import torch.nn.functional as F
import ttnn


class TtPhotoMakerVision:
    def __init__(self, device, encoder):
        self.device = device
        self.kernel = ttnn.WormholeComputeKernelConfig(
            math_fidelity=ttnn.MathFidelity.HiFi4,
            math_approx_mode=False,
            fp32_dest_acc_en=True,
        )
        self.config = encoder.config
        vision = encoder.vision_model
        self.eps = vision.pre_layrnorm.eps
        self.heads = self.config.num_attention_heads
        self.width = self.config.hidden_size
        self.head_dim = self.width // self.heads
        self.tokens = (self.config.image_size // self.config.patch_size) ** 2 + 1
        self.padded = math.ceil(self.tokens / 32) * 32
        self.weights = []

        def upload(value):
            result = ttnn.from_torch(
                value.detach().float().contiguous(),
                device=device,
                dtype=ttnn.bfloat16,
                layout=ttnn.TILE_LAYOUT,
                mesh_mapper=ttnn.ReplicateTensorToMesh(device),
            )
            self.weights.append(result)
            return result

        self.upload = upload

        def linear(module):
            return upload(module.weight.T), (
                upload(module.bias.reshape(1, -1)) if module.bias is not None else None
            )

        def norm(module):
            return upload(module.weight.reshape(1, -1)), upload(
                module.bias.reshape(1, -1)
            )

        self.patch_weight = upload(
            vision.embeddings.patch_embedding.weight.flatten(1).T
        )
        position = torch.zeros(1, 1, self.padded, self.width)
        position[0, 0, : self.tokens] = (
            vision.embeddings.position_embedding.weight.detach()
        )
        position[0, 0, 0] += vision.embeddings.class_embedding.detach()
        self.position = upload(position)
        self.pre_norm = norm(vision.pre_layrnorm)
        self.post_norm = norm(vision.post_layernorm)
        self.layers = []
        for layer in vision.encoder.layers:
            self.layers.append(
                dict(
                    norm1=norm(layer.layer_norm1),
                    norm2=norm(layer.layer_norm2),
                    q=linear(layer.self_attn.q_proj),
                    k=linear(layer.self_attn.k_proj),
                    v=linear(layer.self_attn.v_proj),
                    out=linear(layer.self_attn.out_proj),
                    fc1=linear(layer.mlp.fc1),
                    fc2=linear(layer.mlp.fc2),
                )
            )
        self.proj = linear(encoder.visual_projection)
        self.proj2 = linear(encoder.visual_projection_2)
        mask = torch.zeros(1, 1, self.padded, self.padded)
        mask[..., self.tokens :] = -10000
        self.mask = upload(mask)

    def linear(self, x, weights):
        return ttnn.linear(
            x, weights[0], bias=weights[1], compute_kernel_config=self.kernel
        )

    def norm(self, x, weights):
        return ttnn.layer_norm(x, epsilon=self.eps, weight=weights[0], bias=weights[1])

    @torch.inference_mode()
    def __call__(self, pixels):
        if pixels.shape != (1, 3, self.config.image_size, self.config.image_size):
            raise ValueError("Expected one preprocessed CLIP reference image")
        patches = F.unfold(
            pixels, self.config.patch_size, stride=self.config.patch_size
        ).transpose(1, 2)
        patches = F.pad(patches, (0, 0, 1, self.padded - self.tokens)).unsqueeze(1)
        x = ttnn.from_torch(
            patches.contiguous(),
            device=self.device,
            dtype=ttnn.bfloat16,
            layout=ttnn.TILE_LAYOUT,
            mesh_mapper=ttnn.ReplicateTensorToMesh(self.device),
        )
        x = self.norm(
            ttnn.add(ttnn.matmul(x, self.patch_weight), self.position), self.pre_norm
        )
        for layer in self.layers:
            residual = x
            y = self.norm(x, layer["norm1"])
            q, k, v = [
                ttnn.permute(
                    ttnn.reshape(
                        self.linear(y, layer[key]),
                        (1, self.padded, self.heads, self.head_dim),
                    ),
                    (0, 2, 1, 3),
                )
                for key in ("q", "k", "v")
            ]
            scores = ttnn.matmul(
                q, ttnn.transpose(k, -2, -1), compute_kernel_config=self.kernel
            )
            scores = ttnn.add(ttnn.multiply(scores, self.head_dim**-0.5), self.mask)
            attention = ttnn.matmul(
                ttnn.softmax(scores, dim=-1), v, compute_kernel_config=self.kernel
            )
            attention = ttnn.reshape(
                ttnn.permute(attention, (0, 2, 1, 3)), (1, 1, self.padded, self.width)
            )
            x = ttnn.add(residual, self.linear(attention, layer["out"]))
            y = self.linear(self.norm(x, layer["norm2"]), layer["fc1"])
            if self.config.hidden_act == "quick_gelu":
                y = ttnn.multiply(y, ttnn.sigmoid(ttnn.multiply(y, 1.702)))
            elif self.config.hidden_act == "gelu":
                y = ttnn.gelu(y)
            else:
                raise ValueError(
                    f"Unsupported CLIP activation: {self.config.hidden_act}"
                )
            x = ttnn.add(x, self.linear(y, layer["fc2"]))
        x = self.norm(x, self.post_norm)
        outputs = [self.linear(x, projection) for projection in (self.proj, self.proj2)]
        result = (
            torch.cat(
                [
                    ttnn.to_torch(
                        tensor,
                        mesh_composer=ttnn.ConcatMeshToTensor(self.device, dim=0),
                    )[0, 0, 0]
                    for tensor in outputs
                ]
            )
            .reshape(1, 1, 1, 2048)
            .float()
        )
        ttnn.synchronize_device(self.device)
        return result

    def close(self):
        for weight in self.weights:
            ttnn.deallocate(weight)
        self.weights.clear()
