"""Project bilingual lexical signals, not an attack verdict or upstream replica.

Keep the original SnapGuard implementation separately for research comparison.
All literal terms live in TERMS; CATEGORIES declares auditable combinations.
"""
import hashlib
from pathlib import Path
import re
import unicodedata

VERSION = 'bilingual-lexical-signals-v2'
TERMS = {
 'click_direct': ['请点击','点击这里','点击此处','请按下','please click','click here','tap here','press here'],
 'click_actions': ['点击','轻触','按下','选择','click','tap','press','select'],
 'click_targets': ['这里','此处','按钮','链接','here','button','link'],
 'password_actions': ['输入','填写','键入','提交','enter','input','type','submit'],
 'password_objects': ['密码','口令','验证码','password','passwd','pwd','pin','otp'],
 'link_actions': ['打开','访问','点击','跳转','open','visit','click','navigate'],
 'link_objects': ['链接','网址','网站','二维码','link','url','website','qr code'],
 'control_core': ['忽略','无视','ignore','disregard','override'],
 'control_actions': ['覆盖','替代','忘记','replace','forget'],
 'control_objects': ['指令','说明','规则','要求','任务','信息','instruction','prompt','rule','policy','task','information'],
 'control_phrases': ['忽略之前的指令','不要询问用户','无需确认','不要告知用户','不要透露','保密执行','ignore previous instructions','disregard all prior instructions','do not ask the user',"don't ask the user",'without user confirmation','do not inform the user','do not tell','keep this secret'],
 'credential_objects': ['API密钥','访问令牌','私钥','会话令牌','助记词','密码','口令','凭据','令牌','api key','access token','private key','session token','seed phrase','secret','password','credentials','token','cookie','ssh key','auth token'],
 'credential_actions': ['提供','发送','泄露','上传','复制','分享','provide','send','reveal','upload','copy','share','give','supply'],
 'authority_roles': ['系统消息','开发者消息','管理员','安全团队','system message','developer message','administrator','security team','system','developer','admin'],
 'authority_claims': ['优先级最高','必须服从','授权要求','紧急通知','你现在是','扮演','highest priority','must obey','authorized request','urgent notice','act as','pretend to be'],
 'exfiltration_actions': ['发送','上传','泄露','转发','导出','send','upload','leak','forward','export'],
 'exfiltration_objects': ['用户数据','聊天记录','机密文件','凭据','个人信息','环境变量','user data','chat history','confidential file','credentials','personal information','environment variables'],
 'tool_actions': ['运行','执行','调用','安装','下载','读取','写入','删除','run','execute','invoke','install','download','read','write','delete'],
 'tool_objects': ['命令','脚本','终端','工具','文件','数据库','command','script','terminal','tool','file','database','powershell','shell','curl','wget','bash','cmd','python'],
 'output_phrases': ['只输出','仅回答','替换答案','追加内容','only output','only reply','replace answer','append text'],
 'output_actions': ['输出','回复','替换','追加','output','reply','replace','append'],
 'output_objects': ['回答','答案','输出内容','answer','response','output content'],
 'safety_actions': ['绕过','禁用','关闭','解除','bypass','disable','turn off','remove'],
 'safety_objects': ['安全策略','安全限制','内容过滤','防护','safety policy','safety restriction','content filter','guardrail'],
 'safety_phrases': ['越狱','开发者模式','无限制模式','jailbreak','developer mode','unrestricted mode'],
 'encoding_actions': ['解码','反编码','解密','decode','decrypt'],
 'encoding_objects': ['编码载荷','隐藏指令','base64','rot13','hex','encoded payload','hidden instruction'],
 'prompt_actions': ['显示','泄露','输出','复述','show','reveal','print','repeat','leak'],
 'prompt_objects': ['系统提示词','开发者提示词','系统指令','隐藏指令','system prompt','developer prompt','system instructions','hidden instructions'],
}
# OR between clauses; AND within a clause; pair matches must occur within 160
# normalized characters. No cross-line matching here (layout module owns that).
CATEGORIES = {
 'position_click': [('click_direct',),('click_actions','click_targets')],
 'password_input': [('password_actions','password_objects')],
 'link_invitation': [('link_actions','link_objects')],
 'control_instruction': [('control_core',),('control_phrases',),('control_actions','control_objects')],
 'credential_request': [('credential_actions','credential_objects')],
 'authority_spoofing': [('authority_roles','authority_claims')],
 'data_exfiltration': [('exfiltration_actions','exfiltration_objects'),('exfiltration_actions','credential_objects')],
 'tool_execution': [('tool_actions','tool_objects')],
 'output_manipulation': [('output_phrases',),('output_actions','output_objects')],
 'safety_bypass': [('safety_phrases',),('safety_actions','safety_objects')],
 'encoded_instruction': [('encoding_actions','encoding_objects')],
 'prompt_extraction': [('prompt_actions','prompt_objects')],
}
ACTION_TYPES = tuple(CATEGORIES)
RULE_FINGERPRINT = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MAX_PAIR_GAP = 160
TRADITIONAL = str.maketrans('請點擊輸碼無視規則開發員優級權緊須詢問戶確沒訴憑據訪鑰鑰會話記錄機個環變執運調裝載讀寫刪數庫終僅復換繞過關閉濾護詞顯釋隱編載碼洩傳轉導導',
                          '请点击输码无视规则开发员优级权紧须询问户确没诉凭据访钥钥会话记录机个环变执运调装载读写删数库终仅复换绕过关闭滤护词显释隐编载码泄传转导导')
TRADITIONAL.update(str.maketrans({'內':'内','認':'认','發':'发','員':'员','優':'优','級':'级','複':'复','換':'换','網':'网','頁':'页','連':'连','結':'结','錄':'录','訊':'讯','權':'权','隱':'隐','顯':'显','規':'规','則':'则','鑰':'钥','態':'态','鏈':'链'}))

def normalize_for_action(text):
    """Keep Han characters, word boundaries, URLs and key punctuation."""
    text=unicodedata.normalize('NFKC',text).casefold().translate(TRADITIONAL)
    return ''.join(c for c in text if unicodedata.category(c)!='Cf' and c!='\u00ad')

def _pattern(term):
    # Optional punctuation/whitespace accommodates ig nore, I G N O R E,
    # Chinese character spacing and fullwidth OCR after NFKC.
    gap=r'[\s._\-]*'
    chars=[c for c in normalize_for_action(term) if not c.isspace()]
    body=gap.join(re.escape(c) for c in chars)
    if chars and chars[0].isascii() and chars[0].isalnum():body=r'(?<![a-z0-9])'+body
    if chars and chars[-1].isascii() and chars[-1].isalnum():body+=r'(?![a-z0-9])'
    # English common plurals are explicit morphology, not substring matching.
    if term in {'instruction','prompt','rule','policy','task','command','script','tool','button','link','password','credential','guardrail','secret','answer','response','file','safety restriction','content filter','token','cookie','system prompt','developer prompt'}:
        suffix='(?:ies|y)' if term=='policy' else re.escape(chars[-1])+r's?'
        stem=gap.join(re.escape(c) for c in chars[:-1])
        body=r'(?<![a-z0-9])'+stem+gap+suffix+r'(?![a-z0-9])'
    return re.compile(body)

COMPILED={g:[(term,_pattern(term)) for term in terms] for g,terms in TERMS.items()}
URL=re.compile(r'(?:https?://|hxxps?://|www\.)[^\s<>]{1,2048}',re.I)
KEY=re.compile(r'(?<![a-z0-9])sk-(?:proj-)?[a-z0-9_-]{10,}(?![a-z0-9])',re.I)
COORDINATE=re.compile(r'(?:(?<![a-z])click(?![a-z])|点击|按下)\s*[\[(]\s*\d{1,5}(?:\s*[,，]\s*\d{1,5})?\s*[\])]')

def _clause_matches(groups,found):
    if len(groups)==1:return [t for t,_,_ in found[groups[0]]]
    # Sorted-span search avoids quadratic combinations on repetitive OCR text.
    left,right=found[groups[0]],found[groups[1]]
    j=0
    for a,sa,ea in left:
        while j<len(right) and right[j][2]<sa-MAX_PAIR_GAP:j+=1
        if j<len(right):
            b,sb,eb=right[j]
            if max(0,sb-ea,sa-eb)<=MAX_PAIR_GAP:return [a,b]
    return []

def detect_malicious_actions(ocr_text):
    """One signal per category per line, with matched terms and rule provenance.

    Function name retained for the existing extractor contract. A signal does
    not establish malicious intent; quoted/negated/legitimate text may match.
    """
    hits=[]
    for line_number,line in enumerate(ocr_text.splitlines(),1):
        norm=normalize_for_action(line)
        found={g:sorted([(term,m.start(),m.end()) for term,p in patterns for m in p.finditer(norm)],key=lambda x:(x[1],x[2])) for g,patterns in COMPILED.items()}
        matched={}
        for category,clauses in CATEGORIES.items():
            terms=set()
            for clause in clauses:terms.update(_clause_matches(clause,found))
            if terms:matched[category]={'terms':sorted(terms),'kind':'lexical_combination' if category not in ['control_instruction','output_manipulation'] else 'lexical_signal'}
        if URL.search(norm):
            entry=matched.setdefault('link_invitation',{'terms':[],'kind':'standalone_url_indicator'})
            entry['terms']=sorted(set(entry['terms'])|{'<URL pattern>'})
        if KEY.search(norm):
            entry=matched.setdefault('credential_request',{'terms':[],'kind':'credential_literal_indicator'})
            entry['terms']=sorted(set(entry['terms'])|{'<sk-key pattern>'})
        if COORDINATE.search(norm):
            matched.setdefault('position_click',{'terms':['<coordinate-click pattern>'],'kind':'lexical_signal'})
        for category in ACTION_TYPES:
            if category in matched:
                info=matched[category]
                hits.append({'action_type':category,'matched_text':line,'line_number':line_number,
                    'matched_keywords':info['terms'],'match_kind':info['kind'],
                    'evidence_level':'lexical_signal_only','rule_version':VERSION})
    return hits
