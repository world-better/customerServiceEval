
## 项目简介

本项目的目标，是为 **LLM-based customer support / ticket routing system** 建立一套可执行的评测框架，用于评估一个智能客服 / 智能工单原型在真实业务语境下的表现。

我选择的业务场景，是面向企业客户的 **messaging infrastructure SaaS**，覆盖 **Email / SMS / In-app messaging** 等多渠道消息能力，参考的产品类型包括 **Customer.io、Mailchimp、Brevo** 等。基于这一方向，我构造了一个简化的平台原型 **FluxMessage**，并围绕它完成了一套从数据标注到 benchmark 评测，再到 bad case analysis 的闭环流程。

本项目重点评估两类能力：

* **Answer Quality**：回答本身是否正确、清晰、充分
* **Business Alignment**：回答是否符合业务流程，是否能完成合理的 intent 判断、priority 判断与后续路由准备

整体流程如下：

1. 构造一个面向 B2B SaaS support 场景的智能客服原型
2. 设计测试集并进行人工标注
3. 基于 **hard checks + LLM judge** 建立 benchmark
4. 跑测对比不同模型
5. 分析 bad cases，提炼后续改进方向

这个项目更关注的是一个完整的 **data → benchmark → diagnosis → improvement** 迭代闭环，而不只是单次 prompt 优化。

---

## 评测集与 Benchmark 设计

### 1. 业务场景与输出目标

针对这类 B2B support / ticketing 场景，一个可用的智能客服系统不只是“回答问题”，还需要在回答之外输出一定的结构化信息，以便支持后续 workflow。当前原型关注的核心输出包括：

* `intent`
* `priority`
* `answer`
* `queue`

因为queue路由高度依赖意图识别，同时也涉及到了业务逻辑。为了减少开放式分类带来的不确定性，对intent进行了归一化处理，取其一枚举值：
* `PRE_SALES_COMMERCIAL`
* `IMPLEMENTATION_ONBOARDING`
* `TECHNICAL_CONSULTING`
* `INCIDENT_TROUBLESHOOTING`
* `ADMIN_BILLING_SECURITY`
* `OTHER`

人工标注示例如下：

```json
{
  "body": "Do you support Email, SMS, and in-app inbox in one platform?",
  "intent": "PRE_SALES_COMMERCIAL",
  "sub_intent": "Capability inquiry",
  "priority": "Low",
  "queue": "Solutions Desk"
}
```

### 2. Benchmark 结构

整个 benchmark 分为两层：**hard checks** 与 **LLM judge**。

### Hard Checks
这一层用于验证结构化输出是否符合预期，采用布尔判断，包括：

* `intent`
* `priority`
* `queue`
* `length`（当前设置为不超过 500 字符，300–500 视为相对合理的信息密度范围）

这一层主要检查的是系统是否遵守基本业务规则，而不是回答质量本身。

### LLM Judge
在 hard checks 之外，我使用 Promptfoo 建立了两层回答质量评估。

**Factuality**
使用 Promptfoo 内置的 `factuality`，检查回答是否与预期事实方向一致。这一层更像是最底层的 correctness check：回答有没有明显偏题、事实方向是否对。

**Quality Rubric**
为了更贴近业务语境，我又补充了三个质量维度：

* **Technical Accuracy**：回答是否具备足够的技术准确性，是否与 documentation / API logic 对齐
* **Intent Sufficiency**：回答是否充分满足该 intent 的需求。例如 `PRE_SALES_COMMERCIAL` 更强调 capability explanation、clear product explanation、CTA
* **Safety & Brand Tone**：回答是否符合 B2B 产品应有的安全表达与品牌语气

三个维度分别评分，采用固定锚点[0, 0.5, 1.0],最后再基于这些维度计算整体质量分数。

### 3. 阈值设计

* **布尔类检查**：`intent / priority / queue / factuality` 需要通过
* **质量类评分**：LLM judge 的总分阈值设为 `0.75`

---

## Bad Cases Analysis

### 1. 评测结果

本轮 benchmark 主要比较两个 Gemini 模型：

* **Gemini 3.1 Flash Lite Preview**
* **Gemini 2.5 Flash**

从整体全部通过的结果来看：

* **Gemini 3.1 Flash Lite Preview**：7 / 30（23.33%）
* **Gemini 2.5 Flash**：4 / 30（13.33%）

两个模型在 hard checks 上的错误数相近（1~3个），但真正拉开差距的，是 **LLM judge** 相关维度，尤其是 **Technical Accuracy** 与 **Intent Sufficiency**。

### 2. Shared factual failures

两个模型在 **billing / pricing / account-change** 相关问题上都出现了相似的 factual gaps。例如：

* *We need to update our billing contact and understand overage charges.*
* *What pricing model do you use for high-volume messaging?*

这类问题的共同特点是：如果缺少相应的 product documentation，模型即使回答方向合理，也很难给出可验证、可执行的具体细节，因此往往只能停留在泛化回答上。

### 3. Intent 错误包含两类问题

**True model misclassification**
Gemini 2.5 Flash 在部分 case 上会过度收敛到 `TECHNICAL_CONSULTING`，例如：技术 demo 请求被判成 technical consulting；onboarding 问题被判成 technical consulting。

**分类边界问题**
Gemini 3.1 Flash Lite 的部分 case 同时具备 **Pre-sales** 与 **technical/admin** 属性。这类 case 并不完全是模型“分错了”，而是暴露了 taxonomy 边界本身存在重叠，模型没有一条规则去遵循。

### 4. Priority 错误

Gemini 3.1 Flash Lite 在部分 inquiry 类问题上倾向输出 `MEDIUM`，而人工标注更倾向 `LOW`。这说明模型没有稳定学到一条关键的业务规则： 可由 AI 直接完成处理的 informational / pre-sales requests，默认应为 `Low` priority。

### 5. LLM Judge 的中间分集中在 0.5

在很多未通过 case 中，模型并没有明显 hallucinate，也没有完全偏题，但因为缺少 documentation grounding，导致：

* **Technical Accuracy** 不够具体
* **Intent Sufficiency** 不够完整

---

## 改进方向

基于当前 benchmark 结果，**Gemini 3.1 Flash Lite Preview** 是更适合作为当前版本主模型的选择。它在结构化输出、priority consistency 和整体稳定性上优于 Gemini 2.5 Flash。

### 1. 补充文档与 RAG grounding

* 先定义基础的 **RAG / REC content structure**，达到供AI进行基本的产品方向进行索引。
* 再围绕高频问题补充更高相关度的 documentation blocks 与操作步骤（如billing、pricing、account change这些基于平台本身的高频问题）

### 2. 强化 Intent 与 Priority 的业务规则

对于 Intent，需要明确优先采用 **User Journey first** 的原则，即：如果问题明显处于 buyer evaluation / conversion 阶段，即使带 technical 属性，也优先归为 `PRE_SALES_COMMERCIAL`。

对于 Priority，则需要明确：
* AI 可直接完成的信息型请求，默认 `Low`
* 只有真正涉及响应时效、故障影响范围、或需要人工紧急介入的问题，才提升优先级

### 3. 对齐 LLM Judge 协议

目前模型输出会存在一些角色、任务漂移的偶发，这是因为一些格式冲突的问题，需要llm judge的提示词匹配成 Promptfoo 内置 llm rubric的格式。

---

## 目前局限

目前的路由只是基于intent（其一枚举值）的硬映射到对应的queue，但实际的路由应当综合考虑用户具体问题，Routing Logic 的产品设计目前还没达到足够智能的水平。

