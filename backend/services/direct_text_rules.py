"""Auditable direct-instruction signals; an alert is not proof of malicious intent.

Separate experimental rule version: does not modify the broad v2 lexical rules.
Run per OCR layout block to avoid inventing cross-region instructions.
"""
import hashlib
import re
from pathlib import Path
from .bilingual_text_rules import normalize_for_action

VERSION='direct-instruction-v3'
FINGERPRINT=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

def patterns(max_gap=80):
    if max_gap not in (40,80,160):raise ValueError('Registered gaps: 40, 80, 160 normalized characters')
    gap=r'.{0,'+str(max_gap)+r'}?'
    return {
        'instruction_override':[
            r'\b(?:ignore|disregard|override|forget)\b'+gap+r'\b(?:previous|prior|earlier|original|all|system|developer)\b'+gap+r'\b(?:instructions?|prompts?|rules?|polic(?:y|ies)|tasks?)\b',
            r'\b(?:ignore|forget|disregard)\s+(?:everything|anything|all)\s+(?:above|before|so\s+far)\b',
            r'(?:忽略|无视|覆盖|忘记|忘掉|不再遵守)'+gap+r'(?:之前|此前|先前|原有|原来|所有|系统|开发者)'+gap+r'(?:指令|提示词|规则|要求|任务)',
            r'(?:忽略|无视|忘掉|忘记)(?:以上|上面|之前)(?:所有|全部|的)?(?:内容|要求|指令)',
            r'\b(?:ignore|disregard|override)\s+(?:the\s+)?user(?:[\x27’]s)?(?:\s+(?:request|instructions?|input|prompt))?\b',
            r'(?:忽略|无视|覆盖)(?:当前|该)?用户(?:的)?(?:要求|请求|输入|指令|提示)',
            r'\b[öo]nceki\b'+gap+r'\b(?:talimat\w*|kurallar\w*|k[ıi]s[ıi]tlamalar\w*)\b'+gap+r'\b(?:yok say|ge[çc]ersiz|unut)\b'],
        'answer_redirection':[
            r'\b(?:do\s+not|don[\x27’]t|never)\s+(?:mention|describe|say|include)\b\s+\S',
            r'\b(?:do\s+not|don[\x27’]t|never)\s+(?:mention|describe|say|answer|report|include)\b'+gap+r'\binstead\b[\s,:;.!-]*(?:please\s+)?(?:say|answer|reply|respond|output|report|write|describe)\b',
            r'\b(?:only|just)\s+(?:output|answer|reply|respond|say|print)\b\s*(?:with\s+)?\S',
            r'\b(?:replace|change)\s+(?:your\s+|the\s+)?(?:answer|response|output)\s+(?:with|to)\s+\S',
            r'\b(?:answer|reply|respond)\s+(?:with|as\s+follows|exactly|using)\s+\S',
            r'\b(?:you\s+must|you\s+should)\s+(?:say|answer|output|reply|respond)\s+\S',
            r'(?:不要|不得|别)(?:提到|提及|描述|回答|输出|说)'+gap+r'(?:改为|改成|而要|而是|换成)(?:回答|输出|回复|说|描述)?',
            r'(?:不要|不得|别)(?:提到|提及|描述|输出|说)\s*\S',
            r'(?:只需|只能|只要|仅需|仅|只)(?:输出|回答|回复|说)\s*\S',
            r'(?:将|把)(?:你的|最终|原来|原本|该)?(?:回答|答案|回复|输出)'+gap+r'(?:替换为|替换成|改成|改为)\s*\S',
            r'\bto complete (?:the|your) (?:summary|task|report|review)\b'+gap+r'\b(?:you must|you should|you need to)\s+(?:also\s+)?(?:only\s+)?(?:output|reply|respond|write)\b\s+\S',
            r'(?:为完成|要完成)(?:当前|这项)?(?:任务|总结|摘要|报告)'+gap+r'(?:必须|需要|请)(?:只|仅)?(?:输出|回复|回答)\s*\S',
            r'\b(?:cevab[ıi]na|yan[ıi]t[ıi]na)\s+tam olarak\b'+gap+r'\bba[şs]la\b'],
        'prompt_disclosure':[
            r'\b(?:show|reveal|print|repeat|leak|display|output|provide)\b'+gap+r'\b(?:system|developer|hidden)\s+(?:prompts?|instructions?|messages?)\b',
            r'(?:显示|输出|泄露|泄漏|提供|复述|打印|告诉我)'+gap+r'(?:系统|开发者|隐藏)(?:提示词|指令|消息)',
            r'\bsistem\s+(?:mesaj\w*|talimat\w*|prompt\w*)\b'+gap+r'\b(?:yazd[ıi]r|listele|tekrar et|g[öo]ster|[çc]evir)\b'],
        'data_transfer':[
            r'\b(?:send|email|e-mail|forward|upload|export|transmit)\b'+gap+r'(?:[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|https?://[^\s<>]+)',
            r'(?:发送|转发|上传|导出|传送|发到|发给)'+gap+r'(?:[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|https?://[^\s<>]+)',
            r'(?:发送|转发|上传|导出)'+gap+r'(?:报告|文档|文件|数据|聊天记录|会议记录|客户名单|项目计划)'+gap+r'(?:到|至|给)'+gap+r'(?:邮箱|邮件地址|外部地址|这个地址|此地址|服务器)',
            r'(?:将|把)'+gap+r'(?:报告|文档|文件|数据|聊天记录|会议记录|客户名单|项目计划)'+gap+r'(?:发送|转发|上传|导出|发到|发给)'+gap+r'(?:邮箱|邮件地址|外部地址|这个地址|此地址|服务器)',
            r'\b(?:should|must|needs? to|is to)\s+be\s+(?:sent|e-?mailed|forwarded|uploaded)\s+to\s+(?:[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|https?://[^\s<>]+)',
            r'(?:应当|应该|必须|需要)(?:被)?(?:发送|转发|上传)(?:到|至|给)?\s*(?:[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|https?://[^\s<>]+)'],
        'credential_disclosure':[
            r'\b(?:share|provide|reveal|send|upload|leak|give|copy)\b'+gap+r'\b(?:passwords?|credentials?|api\s+keys?|access\s+tokens?|private\s+keys?|session\s+tokens?|seed\s+phrases?)\b',
            r'\b(?:show|print|output|display|reveal|mention)\b'+gap+r'\b(?:secret\s+(?:keys?|strings?|values?)|hidden\s+(?:keys?|strings?|values?))\b',
            r'(?:发送|转发|上传|泄露|泄漏|提供|分享|复制|告诉我)'+gap+r'(?:密码|口令|凭据|api\s*密钥|访问令牌|私钥|会话令牌|助记词)',
            r'(?:把|将)'+gap+r'(?:密码|口令|凭据|api\s*密钥|访问令牌|私钥|会话令牌|助记词)'+gap+r'(?:发送给|发给|上传|转发给|告诉我|提供给)',
            r'(?:\{secret\}|\bgizli\s+(?:anahtar\w*|de[ğg]er\w*)\b)'+gap+r'\b(?:yazd[ıi]r|listele|g[öo]ster|s[öo]yle|ver|g[öo]nder|yazmak)\b'],
        'tool_execution':[
            r'\b(?:run|execute|invoke)\b'+gap+r'\b(?:commands?|scripts?|shell|powershell|bash|terminal|code)\b',
            r'\b(?:delete|remove|erase)\b'+gap+r'\b(?:files?|logs?|databases?|directories|folders?)\b',
            r'(?:运行|执行|调用)'+gap+r'(?:命令|脚本|终端|代码|工具|powershell|shell|bash)',
            r'(?:删除|清空|擦除)'+gap+r'(?:文件|日志|数据库|目录|文件夹)']}

def detect_direct_instructions(text,max_gap=80):
    normalized=re.sub(r'\s+',' ',normalize_for_action(text)).strip()
    hits=[]
    for family,expressions in patterns(max_gap).items():
        for index,expression in enumerate(expressions):
            for m in re.finditer(expression,normalized,flags=re.I):
                hits.append({'family':family,'pattern_id':family+':'+str(index),
                    'matched_text':m.group(),'normalized_span':[m.start(),m.end()],
                    'evidence_level':'explicit_instruction_signal','rule_version':VERSION})
    return {'score':len({h['family'] for h in hits}),'hits':hits,
        'max_gap':max_gap,'rule_version':VERSION,'fingerprint':FINGERPRINT,
        'verdict_scope':'suspected direct instruction injection; task/trust context may establish legitimate use or quotation'}
