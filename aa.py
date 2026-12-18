from workflows.state import KBState

# 检查字段定义
annotations = KBState.__annotations__
print('KBState 字段：')
for name, type_hint in annotations.items():
    print(f'  {name}: {type_hint}')
print(f'\n共 {len(annotations)} 个字段')

# 创建一个实例
state: KBState = {
    'sources': [],
    'analyses': [],
    'articles': [],
    'review_feedback': '',
    'review_passed': False,
    'iteration': 0,
    'cost_tracker': {},
}
#print(f'实例创建成功，iteration = {state[\"iteration\"]}')
