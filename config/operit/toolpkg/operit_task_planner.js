function main(args) {
  var goal = String((args && args.goal) || '').trim();
  if (!goal) return { goal: '', steps: [], error: 'goal required' };
  var verbs = ['确认目标与输入', '拆分关键步骤', '执行并检查结果', '记录结果与后续'];
  return {
    goal: goal,
    steps: verbs.map(function (v, i) { return { order: i + 1, title: v, target: goal.slice(0, 40) }; })
  };
}
