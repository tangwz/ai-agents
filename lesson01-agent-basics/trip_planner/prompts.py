"""Trip Planner 各个 LLM 节点的提示词。集中放这里，方便上课时对照着改。"""

PARSE_REQUEST = """把用户的旅行需求整理成结构化信息。
今天是 {today}。相对日期（如"下周五"）换算成 YYYY-MM-DD。
用户没提到的字段：出发地默认"上海"，天数默认 3，出发日期默认今天往后 30 天。
已知的用户偏好（用户这次没说到的就沿用）：{known_preferences}

用户需求：
{user_input}"""

SELECT_OPTIONS = """你在帮用户挑去程航班、返程航班和酒店。

出行需求：{request}

去程候选：{outbound}
返程候选：{return_}
酒店候选：{hotels}

挑选原则：
- 去程尽量早到、返程尽量晚走，给游玩留时间；直飞优先
- 满足星级要求；有预算就控制在预算内（机票往返 + 酒店总价）
- ID 必须原样来自候选列表
{feedback}"""

DRAFT_ITINERARY = """为用户排 {days} 天的{city}行程。

酒店在{hotel_area}。已订航班和每天可用时段：
{schedule}
用户兴趣：{interests}

可选景点（只能用这里的 spot_id；indoor=true 表示室内）：
{spots}

要求：
- 只能排在上面列出的可用时段里；某天没有可用时段，activities 就留空
- 每天 2~3 个活动（时段不够就少排），同一天尽量在相近区域
- 同一个景点不要重复安排
- 必须满足这些硬约束：{constraints}"""

INTERPRET_FEEDBACK = """用户在审阅行程后给了反馈，判断下一步怎么做。

当前行程：
{itinerary}

已有硬约束：{constraints}
用户反馈：{feedback}
本轮已经追问过：{clarifications}

判断规则：
- 用户表示满意/确认 → approve
- 用户说清楚了要怎么改 → replan，写清 change_request，列全要改的天 days_to_change
  （对调、挪动涉及的每一天都要列；没列的天系统不会改）
- 用户只说了情况（比如"第二天下雨了"）但没说想怎么调整，而合理的调整方式不止一种 → ask，
  question 里给 2~3 个具体选项（例如"第 2 天全换成室内景点"或"第 2 天和第 3 天对调"）
- 本轮已经追问过 {max_questions} 次，就不要再问了，按最合理的方式 replan
- 天气、身体等会持续影响某天安排的情况，要加成硬约束（如下雨 → 那天 indoor_only）
- 用户明确说某条已有约束不再成立（比如"第二天放晴了"），放进 lifted_constraints；用户没提就不要撤销"""

REVISE_ITINERARY = """修改行程。只改允许改的天，其它天原样保留，不要返回没改的天。

当前行程：
{itinerary}

用户兴趣：{interests}
要改的内容：{change_request}
只允许改：{days_to_change}（返回其它天会被系统丢弃）
已订航班和每天可用时段（不能改）：
{schedule}
必须满足的硬约束：{constraints}
上一版没通过的校验：{violations}

可选景点（只能用这里的 spot_id；indoor=true 表示室内）：
{spots}

注意：只能排在可用时段里；其它天已有的景点不要重复安排；如果在允许改的天之间挪动景点，两天都要返回。"""
