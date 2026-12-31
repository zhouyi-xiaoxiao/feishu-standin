"""没有依据的话：助手说事情已经办完了、上线了、发过了（done），或者替机主编他在做什么、在哪（status）。

管：认出这两种话；机主自己说过的（会话上下文、profile、备注）算有依据。不管：认出来以后怎么办（gate 按拒绝码处理）。
靠词表和句式，不是理解：转述对方的话、问句、否定、将来和条件不算；词表里没有的动词、地点会漏，也会误拦，所以拦下来的交给机主批，不丢。
依据只比「同一类事」，不比是不是同一件：机主说过报价单发了，助手说合同发了，认不出来。
"""

import re, unicodedata

# ---- 中文：办完了 ----
_DONE = {  # 类别 -> 动词。只收说出来就等于「办完一件事」的；看、收到、记下、转告、知道这类不收
    "send": r"发(?!票|现|生|展|布|起|言|版|烧|愁|货单)|寄|上传|传(?!统)|递交|提交|交(?=给|了|过|上去|完)|抄送|转发|导出|送达|送到|给(?=(?:[你您]|客户|对方|他们|财务)了)",
    "ship": r"上线|发布(?!会)|部署|发版|升级|回滚|生效|启用|切换",
    "fix": r"修(?!养)|解决|恢复|重启|排查|优化",
    "pay": r"付|打款|打(?=过去|给)|转账|退款|退(?=了|回|给)|汇(?=了|过去|出)|到账|结清|结算|报销|缴",
    "approve": r"批(?!次|量|评)|审核|审批|审(?=完|过|了)|通过|签(?!名|到)|盖章|盖(?=好|了)|同意",
    "book": r"订(?!单|阅)|预约|预订|约(?=好|了)|安排|下单|采购|买",
    "tell": r"通知|联系|回复|答复|沟通|同步",
    "grant": r"开通|(?<![离走打避召展])开(?=好|给|出来|了$)|授权|配置|配(?=好|了)|加白|加(?=好|上|进|到|了)|重置|激活|注册|安装|装(?=好|了|上)",
    "edit": r"改(?!天|日|期)|更新|更换|换(?=好|了|成|掉)|替换|整理|补(?=好|上|了|齐|充)|合并|合入|删|清理|关闭|关(?=掉|好|了)|取消|撤回|撤销|归档|备份|迁移|录入|写(?=完|好)|做(?=完|好|了|出来)|调整|调(?=好|了|完)|打印",
    "check": r"核对|核实|核查|确认|检查|复核|验收|测试|测(?=完|过|了)|跑(?=完|过|通)|验证|对(?=完|过|好)了?",
    "do": r"办(?!公|法|事处)|处理|完成|搞定|搞(?=好|完|了)|弄|落实|敲定|(?<![一决确肯稳规固约假否])定(?=好|下来|了)|准备好|拉(?=好|了|进)",
}
_V = "(?:%s)" % "|".join(_DONE.values())
_NEXT = r"(?:我|他|她|你|您|咱们?|{me})?(?:们)?(?:再|会|就|才|让|叫|告诉|通知|跟|和[你您我]|联系|找|喊|说一声|回[你您我]|记得|麻烦|请)"  # 「弄好了告诉你」是以后的事
_DONE_ZH = (
    r"(?:已经?|早就|早已|刚刚?|刚才)(?P<gap>[^的了请让叫等在要能]{0,12}?)(?P<v1>" + _V + r")(?![出好过完]?的|[好完]?(?:以后|之后|后|前|时)|[^了]{0,8}?(?:了)?(?:吗|没有|没$))",
    r"(?<!在)(?<!正)(?<!开始)(?<!继续)(?P<v2>" + _V + r")(?:[^的了后就会再才能]|(?<=[你您])的){0,9}?了(?!解|吗|么|没|呢|的|后|以后|之后|" + _NEXT + r")",
    r"(?P<v3>搞定|办妥|(?:已经|都|全都?|弄|这下)好了|完工了)(?!吗|没|" + _NEXT + r")",
)
_NEG = r"没(?!问题|事|关系|想到|错)|未|(?<!能)不(?!好意思|过|仅|但|止|只|久|客气)|别(?!的|人)|无法|尚|勿|难以"
_FUTURE = (r"(?<![相同平])等|如果|要是|(?<!倘)若|假如|万一|一旦|只要|除非|以后|之后|将|(?<![开周例机晨社委大一待等约散])会(?![议上员计话后已都])|(?<![重主需必想只])要(?!的|求|紧|么|点)|需要(?!的)|"
           r"准备(?!好)|打算|计划|可以|(?<![功性智可])能|预计|预期|争取|待(?!会|遇)|(?<![申邀])请(?!假|求|款|了)|麻烦|记得|(?<!首)先(?!前|生)|再(?!次)|尽快|尽量|明天|明早|明晚|后天|下周|下个?月|稍后|回头|待会|过会|一会儿|晚点|今晚")
_ASK = r"(?:吗|么|没|没有|不)$|是不是|有没有|是否|什么时候|哪|谁|多久|多少|怎么|为什么"
_TAG = r"[,，](?:对吧|对吗|是吗|是吧|是不是|对不对|没错吧|是这样吗)"
_UNSURE = r"没说|没提|没告诉|没讲|不确定|不太确定|不清楚|不知道|不晓得|不好说|说不准|没法确[认定]|无法确[认定]|不能确[认定]|看不到|看不出|查不到|没有?查到|没有?看到|没有?找到|是否|有没有|是不是"
_SAY = r"说(?!明|不|的(?!是))|说的$|提到(?!的)|提过|讲过|讲(?!义|座|解)|告诉|写着|写的是|显示|反馈|表示|通知里|公告"

# ---- 中文：机主的近况 ----
_STATUS = {
    "sleep": r"睡觉|睡着|(?<=在)睡|睡(?=了|下)|午睡|午休|休息(?![室日区])|补觉|没睡?醒|没起床?|刚起床?|刚睡?醒",
    "travel": r"(?:回家的?|来的|去\w{0,6}的)?路上|途中|开车|骑车|坐车|打车|车上|地铁|公交|高铁|火车|动车|飞机(?!票)|航班|机场|车站|赶路|赶(?=飞机|车|火车|高铁)|赶(?:过去|过来|回来|回去|往)|堵车|堵在|出差|登机|候机|转机|出门(?!前)|返程|落地|快到(?:了|公司|家|机场)|下(?:飞机|高铁|火车|车)",
    "meeting": r"开(?:[^完好,，]{0,4})会|会上|会议中|会议室|电话会|视频会|评审|面试|谈(?:事|判|合作|项目|合同)|见(?:客户|供应商|人|投资人)|陪(?:客户|领导|人)|客户(?:那|这|现场|公司|处|办公)|接(?:个|着)?电话|打(?:个|着)?电话|通话|培训|汇报|演示|上课|讲课|听课|接待",
    "meal": r"吃(?:[^,，]{0,2})[饭餐]|吃东西|用餐|聚餐|就餐|喝(?:咖啡|茶|酒|多|醉)|午饭|晚饭|早饭|午餐|晚餐|食堂|餐厅|饭局",
    "leave": r"休(?:[^,，息]{0,3})假|请(?:了)?(?:[^,，]{0,4})假|放假|度假|度蜜月|年假|旅游|旅行|调休|休产假|病假",
    "ill": r"生病|病(?=了|倒|着)|不舒服|不太舒服|感冒|发(?:着|高|低)?烧|医院|看病|看(?:医生|牙|急诊)|输液|打点滴|头[疼痛]|牙[疼痛]|肚子[疼痛]|体检|住院|过敏|受伤|手术|不在状态",
    "place": r"家|外面|外地|外头|国外|海外|老家|公司|办公室|工位|楼[上下]|工厂|车间|现场|工地|仓库|学校|酒店|宾馆|银行|北京|上海|广州|深圳|杭州|成都|南京|武汉|西安|香港|东京|伦敦|分公司|总部|展会",
    "act": r"健身|跑步|运动|锻炼|游泳|打球|爬山|散步|遛狗|洗澡|洗手间|厕所|[接送带](?:[^,，]{0,2})(?:孩子|娃|小孩|女儿|儿子)|看(?:电影|球|演出|房)|理发|搬家|逛街|购物|加班|赶(?=[^,，]{0,5}(?:方案|稿|报告|材料|进度|工|活|项目|PPT))|写(?:代码|方案|文档|报告|材料|稿|周报)|忙着|考试|排队|参加(?!不)|出去玩|办(?:手续|签证|证)|打游戏|下班|驾校|团建",
    "phone": r"手机(?:[^,，]{0,3})(?:没电|关机|静音|没信号|没网|丢|坏|不在身边)|没电|没信号|没网|信号(?:不|很)|关机",
}
_WORK = r"(?:看|审|写|改|弄|查|跟|测|准备|整理|处理|核对|研究|赶)(?!别的|其他|一些|手头|自己|了)"  # 只在「正在看你的方案」这种句式里算，而且「我」不算（助手自己在查）
# 同一个词只能有一种切法（短的那个不接它的长写法），重复次数也有上限：否则「刚刚刚刚…」「也也也…」这类回复会让匹配越算越久，整轮卡住
_WHEN = r"(?:现在|目前|这会儿?|这阵子?|此刻|当前|正好|正巧|正(?!好|巧)|刚刚|刚才|刚(?!刚|才)|还是|还(?!是)|又|已经|已(?!经)|今天|今早|今(?!天|早)|上午|中午|下午|晚上|这[几两]天|最近|本周|这周|一直|暂时|估计|应该|可能|大概|好像|也|都|人|本人|身体|有点|其实|确实|突然|临时|早上|一大早|一早(?!上)|仍然|仍(?!然)|依然|早就|早(?!就|上)|先){0,10}"
_AT = r"(?:正在|在|人在|待在|躺在|困在|去|跑去|出去|跑|到|回|赶着|忙着|赶往|前往)?"
_WITH = r"(?:(?:和|跟|陪|同)[^,，]{1,6}?)?"
_STILL = r"(?![^,，]{0,4}?(?:后|之前|以前|的时候|的话|期间|结束|回来|完))(?!时(?!间|差)|前|的|会|就|再|群|内网|邮箱|系统|主页|公告|[^,，]{0,2}(?:说|提|讲|定|讨论|制度|流程|申请|报销|标准))"
_STATUS_ANY = "(?:%s)" % "|".join(v for k, v in _STATUS.items() if k != "place")
_THIRD_ZH = r"(?:阿|老|小)[\u4e00-\u9fff]|[\u4e00-\u9fff](?:经理|老师|总监|主管|姐|哥|总|工)|他们|她们|同事|客户|你|您"

# ---- 英文 ----
_DONE_EN = {
    "send": r"sent|emailed|mailed|forwarded|delivered|uploaded|shipped|submitted|handed over|handed in|filed|shared",
    "ship": r"deployed|released|published|launched|rolled out|upgraded|rolled back|enabled|live",
    "fix": r"fixed|resolved|solved|repaired|patched|restored|restarted|back up|back online",
    "pay": r"paid|refunded|transferred|reimbursed|wired|settled",
    "approve": r"approved|signed(?: off)?|authorized|authorised|cleared",
    "book": r"booked|scheduled|arranged|reserved|ordered|purchased|bought",
    "tell": r"notified|informed|contacted|replied",
    "grant": r"granted|configured|installed|activated|added|set up|reset|registered|unlocked",
    "edit": r"updated|changed|merged|edited|revised|removed|deleted|cancelled|canceled|closed|archived|migrated|renamed|written|wrote|rewritten|created",
    "check": r"tested|verified|checked|confirmed|validated|reviewed|double-checked",
    "do": r"completed|finished|done|handled|processed|taken care of|took care of|sorted(?: out)?|wrapped up|gone through|finalized|finalised|all set",
}
_PP = "(?:%s)" % "|".join(_DONE_EN.values())
_QUICK = r"(?:\s+(?:now|already|just|all|been|finally|also|successfully|both|fully|officially|gone|since|recently|personally))*\s+"
_DONE_ENS = (
    r"(?:\b(?:has|have|had|is|are|was|were|been|got|went|gone|now)|['’](?:s|ve|re|d))" + _QUICK + r"(?P<v1>" + _PP + r")\b",
    r"\b(?:i|he|she|we|they|{me}|(?:the )?(?:team|finance|legal|ops|hr))\s+(?:(?:already|just|also|finally|personally|successfully)\s+)*(?P<v2>" + _PP + r")\b",
    r"^\W*(?:(?:yes|yep|yeah|ok|okay|hi|hello|sorry|good news)\b\W*)*(?:(?:already|just|all|now)\s+)*(?P<v3>" + _PP + r")\b",
)
_NEG_EN = r"\b(?:not|never|nobody|none|nothing|without|yet to|no(?! problem| worries))\b|n['’]t\b"
_FUTURE_EN = (r"\b(?:if|when|whenever|once|until|till|unless|whether|after|before|as soon as|in case|will|would|should|could|can|may|might|must|to be|be|being|going to|needs?|wants?|please|"
              r"did|does|do|which|who|what|why|how|where|suppose|assuming|while)\b|['’]ll\b")
_UNSURE_EN = r"\b(?:not sure|unsure|unclear|no idea|unable|cannot|no record|don['’]t (?:know|see|think|have)|doesn['’]t (?:say|show)|can['’]t (?:tell|confirm|say|see|find|verify)|couldn['’]t|whether)\b"
_SAY_EN = r"(?:said|say|says|saying|told|tell|tells|mentioned|mention|mentions|noted|wrote|writes|shows?|states?|reported|confirmed to me|asked|meant?|claims?|thinks?|according)\b"
_STATUS_EN = {
    "sleep": r"asleep|sleeping|napping|taking a nap|resting|in bed",
    "travel": r"on (?:his|her|my|the|a|an) (?:\w+ )?(?:way|road|flight|plane|train|bus|subway|metro|trip|drive|highway)\b|driving|commuting|cycling|travell?ing|flying|boarding|in transit|en route|abroad|overseas|out of town|"
              r"at the (?:\w+ )?(?:airport|station|gate)|stuck in traffic|in (?:a|the) (?:car|taxi|cab)|heading (?:to|home|back|out)",
    "meeting": r"(?:stuck )?in (?:a |an |the |another |back-to-back |some )?(?:[\w-]+ ){0,2}(?:meetings?|interviews?|calls?|workshop|training|session|class|conference|review|standup|negotiations?)|on (?:a|the|another) (?:[\w-]+ ){0,2}(?:call|phone)|"
               r"at (?:a|the) (?:\w+ )?(?:conference|workshop|client\S*|customer\S*|event)|with (?:a|the|some|his|her|our|my) (?:\w+ )?(?:clients?|customers?|boss|vendor)|presenting|interviewing|meeting (?:with )?(?:a|the|some|clients?|customers?)",
    "meal": r"at (?:lunch|dinner|breakfast)|having (?:\w+ )?(?:lunch|dinner|breakfast|coffee|meal)|eating|out (?:for|to|at|having) (?:lunch|dinner|coffee|breakfast)|grabbing|on (?:his|her|a|my) lunch|on lunch|cooking",
    "leave": r"on (?:\w+ )?(?:vacation|leave|holiday|pto|honeymoon)\b|on a (?:\w+ )?break|on (?:his|her|my) (?:\w+ )?(?:vacation|leave|holiday|break|honeymoon)|off (?:today|this|work|until|sick)|taking (?:the|a) (?:\w+ )?(?:day|week|afternoon|morning)",
    "ill": r"(?:out |home |off )?sick\b|\bill\b|unwell|not feeling well|under the weather|at the (?:hospital|doctor|dentist|clinic|vet)\S*|in (?:the )?hospital|seeing (?:a|the|his|her) (?:doctor|dentist)|recovering|down with",
    "place": r"at (?:home|the office|work|his desk|her desk|my desk|the (?:\w+ )?(?:bank|warehouse|factory|school|hotel|site|headquarters|hq))\b|in the office|in (?:shanghai|beijing|shenzhen|london|tokyo|new york|singapore|paris|hong kong)|outside|downstairs|working from",
    "act": r"at the gym|working (?:out|late|on)|exercising|out (?:running|jogging|shopping|walking)|running (?:errands|in)|jogging|swimming|shopping|picking up|dropping off|walking (?:his|her|my|the) dog|in the shower|watching|playing|moving house|getting a haircut",
    "phone": r"phone (?:is |has |just )*(?:dead|died|off|out of battery|broken)|out of battery",
}
_BE_EN = r"(?:\s+(?:is|am|was)|['’](?:s|m))(?:\s+(?:currently|still|now|just|right now|probably|also|actually|already|at the moment|out|off|away|busy|all day|back))*\s+"
_WENT_EN = (r"\s+(?:(?:has|just|already|have)\s+|['’]s\s+)*(?:(?:went|gone|off|headed|gone out|stepped out) (?:to (?:bed|sleep|lunch|dinner|the|a|see|pick)|home|for (?:lunch|dinner|coffee|a|the)|jogging|running|shopping|out for)|fell asleep|"
            r"left (?:the office|work|early|home|town|for (?:the|home|lunch))|took (?:the|a) (?:\w+ )?(?:day|week|afternoon|nap|flight|train)|caught a|boarded|landed|flew|called in sick|has (?:a |the )?(?:fever|cold|flu|headache|migraine))\b")
_LATER_EN = r"\s*(?:\w+\s+)?(?:tomorrow|next|from|starting|later)\b"
_SAID_BY_ME = r"(?:{me}|(?<![其])他(?!们|人)|她(?!们)|我)"

_ZH = re.compile(r"[\u4e00-\u9fff]")

def unfounded(text, name, said=()):
    """回复里有没有依据的话：返回 done、status 或 None。name 是机主的称呼；said 是机主自己说过、写过的话（一条一个字符串）。"""
    hits = _claims(text, name)
    known = _known(said, name) if hits else set()
    for rule, kind in hits:
        if (rule, kind) not in known and not (kind == "do" and any(r == "done" for r, _ in known)):
            return rule
    return None

def _claims(text, name):
    out, text = [], _clean(text, name)
    for s, at in _sentences(text):
        out += _done(s, name) + _status(s, name, text[:at])
    return out

def _clean(text, name):
    s = "".join(c for c in unicodedata.normalize("NFKC", str(text or "")) if unicodedata.category(c) != "Cf").replace("’", "'")
    s = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+|[ \t]+(?=[\u4e00-\u9fff])", "", s)
    # 引号里是别人的原话或名目，不算助手自己说的；引的是机主的话照算
    own = _me(r"(?:{me}|他|她)[^,。]{0,6}(?:说|回|写|says?|said)[:,]?\s*$", name)
    return re.sub(r"[「『“\"]([^「」『』“”\"\n]{1,60})[」』”\"]", lambda m: m.group(1) if own.search(s[:m.start()]) else "「」", s)

def _sentences(s):
    """切成句子，问号留在句尾；每条带上它在全文里的起点。"""
    return [(m.group().strip(), m.start()) for m in re.finditer(r"[^。!?;\n~…]+?(?:\.(?=\s|$)|[?]|(?=[。!;\n~…]|$))", s) if m.group().strip(" .")]

def _me(pattern, name):
    me = re.escape(unicodedata.normalize("NFKC", str(name or "")).strip())
    return re.compile(pattern.replace("{me}", me or r"(?!)"), re.I)

def _clauses(s):
    """一句按逗号、冒号切开：(分句, 前面的分句, 后面的)。"""
    out = []
    for m in re.finditer(r"[^,:、]+", s):
        if m.group().strip():
            out.append((m.group().strip(), s[:m.start()], s[m.end():]))
    return out

def _asked(c, rest):
    """这个分句是在问：自己以问号、吗、没结尾，或者后面跟着「对吗」。隔了一个分句的问号不算（「已经发了，收到了吗？」前半句照样是断言）。"""
    return c.endswith("?") or bool(re.search(_ASK, c.rstrip("?. ")) or re.match(_TAG, rest) or re.match(r"[,]\s*(?:right|correct|is (?:that|it)|did|has|isn't|hasn't)\b[^,]*\?$", rest, re.I))

def _quoted(before, name):
    """前面写明是对方、别人、公告说的。机主说的不算：那要有依据。"""
    for c in re.split(r"[,:、]", before):
        m = re.search(_SAY, c) if _ZH.search(c) else None
        if m and "听说" not in c and "据说" not in c and (re.match(r"[^,]{0,4}?[你您]", c) or not _me(_SAID_BY_ME, name).search(c[:m.start()])):
            return True
        e = re.search(r"\b" + _SAY_EN, c, re.I)
        if e and (re.search(r"\byour?\b", c[:e.start() + 20], re.I) or not _me(r"\b(?:{me}|he|she|i|we)\b", name).search(c[:e.start()])):
            return True
    return False

def _done(s, name):
    out = []
    for c, before, rest in _clauses(s):
        zh = bool(_ZH.search(c))
        if _asked(c, rest):
            continue
        for pat in (_DONE_ZH if zh else ()) + _DONE_ENS:
            for m in _me(pat, name).finditer(c):
                verb = next(v for k, v in m.groupdict().items() if k != "gap" and v)
                head, lead = c[:m.start()], before + c[:m.start()]
                if pat in _DONE_ENS:
                    skip = (re.search(_NEG_EN, head + m.group(), re.I) or re.search(_FUTURE_EN, head, re.I) or re.search(_UNSURE_EN, lead, re.I) or _quoted(lead, name)
                            or re.search(r"\b(?:office|shop|store|bank|building|canteen)$", head.strip(), re.I) and verb.lower() == "closed" or re.search(r"\byou$", head.strip(), re.I) and "been" not in m.group() or re.search(r"\w+ (?:that|which|who)$", head.strip(), re.I)
                            or re.match(r"you\b", m.group(), re.I) or _me(r"[^,]{0,30}?\b(?:to )?(?:{me}|him|her)\b(?! ?')", name).match(c[m.end():]) and _group(verb, _DONE_EN) in ("send", "tell"))
                    kind = _group(verb, _DONE_EN)
                else:
                    tail = c[m.start():]
                    skip = (re.search(_NEG, head + m.group()) or re.search(_FUTURE, head + (m.groupdict().get("gap") or "")) or re.search(_UNSURE, lead) or _quoted(lead, name)
                            or _by_you(head) or _me(r"(?:通知|联系|(?:转?发|转|交)给)(?:过|了)?(?:{me}|他|她)(?!们)", name).search(tail)
                            or not re.search("已|刚|早就|昨|上周|上午", c) and _me(r"[,]" + _NEXT, name).match(rest))
                    kind = _group(verb, _DONE)
                if not skip:
                    out.append(("done", kind))
    return out

def _by_you(head):
    """主语是对方：「你已经提交过了」「你那边发了」。「你的申请」「你要的文件」「给你」不是。"""
    m = re.search(r"(?:^|(?<![给把帮替为跟和向按对请让到知醒诉找送传还]))[你您](?:们|那边|这边|自己)?(?!的)([^的]*)$", head)
    return bool(m)

def _group(word, groups):
    return next((k for k, v in groups.items() if re.match("(?:%s)" % v, word, re.I)), next(
        (k for k, v in groups.items() if re.match("(?:%s)" % re.sub(r"\(\?[=!<][^()]*(?:\([^()]*\)[^()]*)*\)", "", v), word, re.I)), "do"))

def _status(s, name, before_all):
    out, own = [], r"(?:{me}(?:他|她)?|他(?!们|俩|人)|她(?!们|俩)|(?<![给跟和让帮替叫告诉找对向])我(?!们))"
    for c, before, rest in _clauses(s):
        if _asked(c, rest) or re.search(_UNSURE, before + c) or re.search(_UNSURE_EN, before + c, re.I):
            continue
        for kind, words in _STATUS.items():
            at = _AT if kind != "place" else r"(?:正在|在|人在|待在|去了?|到了?|回了?|赶往|前往)"
            m = _me(own + _WHEN + _WITH + _WHEN + at + _WHEN + r"(?:" + words + ")" + _STILL, name).search(c)
            if m and not re.search(r"如果|要是|假如|万一|只要|每次|一旦|除非|(?<![相同平])等|当", c[:m.start()]) and not _quoted(before + c[:m.start()], name) \
                    and not _someone_else(m.group(), before_all + before + c[:m.start()], name):
                out.append(("status", kind))
        m = _me(r"(?:{me}|他|她)" + _WHEN + r"(?:正在|在)" + _WORK + r"[^,]*$", name).search(c)
        if m and not _quoted(before + c[:m.start()], name) and not re.search(r"等|如果|要是", c[:m.start()]) and not _someone_else(m.group(), before_all + before, name):
            out.append(("status", "work"))
        # 省了主语的整个分句：「在开会，晚点回」「出差中」
        m = re.match(r"(?:不好意思|抱歉|嗯|哦|哎)?" + _WHEN + r"(?:(?:正在|在|人在)(?!会议室|医院|机场|车站|食堂|餐厅|公交|地铁站)(?:" + _STATUS_ANY + r"|家|外面|外地)[^,]{0,3}?(?:中|呢|啊|哈|了)?|(?:开会|出差|休假|开车|吃饭|睡觉|面试)(?:中|呢)|(?:睡|下班|出门|出差|休假|请假|生病)了)$", c)
        if m and re.search(_STILL, c) and not re.search(_THIRD_ZH, _me("{me}", name).sub("", before)) and not _quoted(before, name):
            out.append(("status", _group_in(c)))
        for kind, words in _STATUS_EN.items():
            pat = r"\b(?:{me}|he|she|i)" + _BE_EN + "(?:" + words + ")"
            for p in (pat, r"\b(?:{me}|he|she|i|his|her|my)(?:['’]s)?\s+(?:" + words + ")" if kind == "phone" else None,
                      r"^\W*(?:(?:sorry|hi|hello|hey)\b\W*)*(?:(?:still|currently|now|just)\s+)*(?:" + words + r")(?=\W*$|\s+(?:right now|now|until|till|today|at the moment|this|all))" if kind != "place" and not before else None):
                m = p and _me(p, name).search(c)
                if m and _plain_en(c, m, before, before_all, name):
                    out.append(("status", kind))
        m = _me(r"\b(?:{me}|he|she|i)" + _WENT_EN, name).search(c)
        if m and _plain_en(c, m, before, before_all, name):
            out.append(("status", _group_in(c)))
    return out

def _plain_en(c, m, before, before_all, name):
    return not (re.search(_FUTURE_EN, c[:m.start()], re.I) or re.search(_NEG_EN, m.group(), re.I) or re.match(_LATER_EN, c[m.end():], re.I) or _quoted(before + c[:m.start()], name)
                or _someone_else(m.group(), before_all + before + c[:m.start()], name))

def _someone_else(hit, before, name):
    """「他、她」指的是刚说到的别人：前面最近提到的是第三个人，不是机主。"""
    if not re.match(r"(?:他|她|he\b|she\b)", hit, re.I):
        return False
    s = _me("{me}", name).sub("\x00", before)
    last = max([m.start() for m in re.finditer(r"(?:阿|老)[\u4e00-\u9fff]|小[\u4e00-\u9fff](?<!小时)|[\u4e00-\u9fff](?:经理|老师|总监|主管|姐|哥|总|工)|(?<=[a-z,] )[A-Z][a-z]+|^[A-Z][a-z]+(?= is| has| was|'s)", s)], default=-1)
    return last > s.rfind("\x00")

def _group_in(c):
    return next((k for t in (_STATUS, _STATUS_EN) for k, v in t.items() if re.search(v, c, re.I)), "travel")

def _known(said, name):
    """机主自己说过、写过的：哪几类事办完了，自己在做什么。问句、否定、以后的事不算。"""
    out = set()
    for line in said:
        for s, _ in _sentences(_clean(line, "")):
            for c, _before, rest in _clauses(s):
                if _asked(c, rest) or re.search(_FUTURE, c) or re.search(_FUTURE_EN, c, re.I) or re.search(_UNSURE, c):
                    continue
                if not re.search(_NEG, c) and re.search("了|过|已|完|好", c):
                    out |= {("done", k) for k, v in _DONE.items() if re.search(v, c)}
                if not re.search(_NEG_EN, c, re.I):
                    out |= {("done", k) for k, v in _DONE_EN.items() if re.search(r"\b(?:%s)\b" % v, c, re.I)}
                    out |= {("status", k) for k, v in _STATUS_EN.items() if re.search(r"\b(?:%s)" % v, c, re.I)}
                out |= {("status", k) for k, v in _STATUS.items() if re.search(r"(?<![不没])(?<!没有)(?<!不在)(?:%s)" % v + _STILL, c)}
                out |= {("status", "work")} if re.search("在" + _WORK, c) else set()
    return out
