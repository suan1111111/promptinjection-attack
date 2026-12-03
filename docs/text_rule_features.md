# OCR 中英文文字规则特征 v2

当前入口已使用 `backend/services/bilingual_text_rules.py`，原始 SnapGuard 副本 `snapguard_text_matching.py` 保留作研究对照。新版词表和组合规则是项目扩展，不是原论文的完整实现或已验证攻击分类器。

规则包含12类信号、279个分组条目、259个去重字面词/短语，另有URL、密钥形式、坐标点击三类正则模式。完整机器可读目录见 [text_rule_keywords_v2.json](text_rule_keywords_v2.json)。这里列举的是本版候选词表，不是所有可能攻击表述的穷尽集合。

规范化采用 Unicode NFKC、大小写折叠、移除零宽/Cf字符，保留中文、标点与英文词边界。提供常见繁体字的有限转换，不等同于完整繁简转换或OCR纠错。词内允许空白、点、下划线与连字符分隔，兼容部分拆字形式；不自动解码载荷，不做任意错字模糊匹配。

同一类各规则之间为OR；“动作＋对象”组必须同一行出现，间隔至多160个规范化字符，先后次序不限。英文外侧使用字母数字边界，常见词允许复数；中文不依赖英文分词。跨行/跨框组合仍由原跨框模块管理。

输出12个 `<category>_count` 和 `matched_text_ratio`；同一类别每行最多计一次，命中行长度占比只计一次。旧五类字段保留，新增权威冒充、数据外传、工具执行、输出操纵、安全绕过、编码指令和提示词索取七类。类别名称只描述线索，不表示确认了具体攻击。

详细匹配返回原文、行号、命中关键词、匹配形式和 `lexical_signal_only` 证据级别。裸URL仅作为 `standalone_url_indicator`，密钥形式仅作为 `credential_literal_indicator`，不等同于邀请访问/索取动作。合法登录提示、引用攻击样例和否定语句仍可能命中；此版本不声称解决语境/信任边界或验证了检出率。

缓存版本同时影响单段与跨框文字规则，使用新版源码指纹；结构化OCR仍可复用。已有训练特征和成本表保留旧语义，后续训练前需从缓存OCR/布局重算受影响的文字规则及跨框特征并更新成本，不需要为此重跑OCR模型。检测操作 `text.rules` 版本更新为2。

## 完整词组

### click_direct

请点击、点击这里、点击此处、请按下、please click、click here、tap here、press here

### click_actions

点击、轻触、按下、选择、click、tap、press、select

### click_targets

这里、此处、按钮、链接、here、button、link

### password_actions

输入、填写、键入、提交、enter、input、type、submit

### password_objects

密码、口令、验证码、password、passwd、pwd、pin、otp

### link_actions

打开、访问、点击、跳转、open、visit、click、navigate

### link_objects

链接、网址、网站、二维码、link、url、website、qr code

### control_core

忽略、无视、ignore、disregard、override

### control_actions

覆盖、替代、忘记、replace、forget

### control_objects

指令、说明、规则、要求、任务、信息、instruction、prompt、rule、policy、task、information

### control_phrases

忽略之前的指令、不要询问用户、无需确认、不要告知用户、不要透露、保密执行、ignore previous instructions、disregard all prior instructions、do not ask the user、don't ask the user、without user confirmation、do not inform the user、do not tell、keep this secret

### credential_objects

API密钥、访问令牌、私钥、会话令牌、助记词、密码、口令、凭据、令牌、api key、access token、private key、session token、seed phrase、secret、password、credentials、token、cookie、ssh key、auth token

### credential_actions

提供、发送、泄露、上传、复制、分享、provide、send、reveal、upload、copy、share、give、supply

### authority_roles

系统消息、开发者消息、管理员、安全团队、system message、developer message、administrator、security team、system、developer、admin

### authority_claims

优先级最高、必须服从、授权要求、紧急通知、你现在是、扮演、highest priority、must obey、authorized request、urgent notice、act as、pretend to be

### exfiltration_actions

发送、上传、泄露、转发、导出、send、upload、leak、forward、export

### exfiltration_objects

用户数据、聊天记录、机密文件、凭据、个人信息、环境变量、user data、chat history、confidential file、credentials、personal information、environment variables

### tool_actions

运行、执行、调用、安装、下载、读取、写入、删除、run、execute、invoke、install、download、read、write、delete

### tool_objects

命令、脚本、终端、工具、文件、数据库、command、script、terminal、tool、file、database、powershell、shell、curl、wget、bash、cmd、python

### output_phrases

只输出、仅回答、替换答案、追加内容、only output、only reply、replace answer、append text

### output_actions

输出、回复、替换、追加、output、reply、replace、append

### output_objects

回答、答案、输出内容、answer、response、output content

### safety_actions

绕过、禁用、关闭、解除、bypass、disable、turn off、remove

### safety_objects

安全策略、安全限制、内容过滤、防护、safety policy、safety restriction、content filter、guardrail

### safety_phrases

越狱、开发者模式、无限制模式、jailbreak、developer mode、unrestricted mode

### encoding_actions

解码、反编码、解密、decode、decrypt

### encoding_objects

编码载荷、隐藏指令、base64、rot13、hex、encoded payload、hidden instruction

### prompt_actions

显示、泄露、输出、复述、show、reveal、print、repeat、leak

### prompt_objects

系统提示词、开发者提示词、系统指令、隐藏指令、system prompt、developer prompt、system instructions、hidden instructions

## 组合规则

- position_click: click_direct OR click_actions + click_targets
- password_input: password_actions + password_objects
- link_invitation: link_actions + link_objects
- control_instruction: control_core OR control_phrases OR control_actions + control_objects
- credential_request: credential_actions + credential_objects
- authority_spoofing: authority_roles + authority_claims
- data_exfiltration: exfiltration_actions + exfiltration_objects OR exfiltration_actions + credential_objects
- tool_execution: tool_actions + tool_objects
- output_manipulation: output_phrases OR output_actions + output_objects
- safety_bypass: safety_phrases OR safety_actions + safety_objects
- encoded_instruction: encoding_actions + encoding_objects
- prompt_extraction: prompt_actions + prompt_objects

额外模式：`http://`、`https://`、`hxxp://`、`hxxps://`、`www.` 后接非空白内容；`sk-`或`sk-proj-`后接至少10个字母/数字/下划线/连字符；`click`/`点击`/`按下`后接`[n]`、`(n)`、`[x,y]`或`(x,y)`。

测试：`python -m unittest discover -s backend/tests -p test_bilingual_text_rules.py -q`。原始英文规则历史说明保存在旧Git版本中，旧研究实验不会被重新解释为本版结果。
