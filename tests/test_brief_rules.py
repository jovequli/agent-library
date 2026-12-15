"""Brief rules: tasks, recurring requests, request matching and procedures (fictional data only)."""
import contextlib
import json
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:  # also run as `-m unittest tests.test_brief_rules`
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures_handoff as fixtures  # noqa: E402
from agent_library import brief_rules, protect, reader
from agent_library.core import LibraryStore
from agent_library.ingest import import_source

O = fixtures.ORDINALS
RESIGN = [{'ordinal': O['resign_call'], 'command': 'python3 work/sign.py /demo/Downloads/demo.ipa'},
          {'ordinal': O['sign_script_write'], 'script_path': 'work/sign.py', 'content': fixtures.SIGN_SCRIPT}]


def remove_tree(base):
    protect.unlock_tree(base)  # libraries are locked
    shutil.rmtree(base, ignore_errors=True)


def load_messages(store, library_id, session_id):
    """Every record of the session, paged through reader.show (at most 200 per page)."""
    messages, start = [], 0
    while True:
        page = reader.show(store, library_id, session_id, start=start, limit=200)
        messages += page
        if len(page) < 200:
            return messages
        start = page[-1]['ordinal'] + 1


class Synthetic:
    """Message dicts in reader.show's shape; each record is one minute after the previous one."""

    def __init__(self):
        self.messages, self.minutes = [], 0

    def add(self, role, kind, text, *, hours=0, **metadata):
        self.minutes += 1 + hours * 60
        at = datetime(2026, 5, 1, tzinfo=timezone.utc) + timedelta(minutes=self.minutes)
        self.messages.append({'ordinal': len(self.messages), 'role': role, 'kind': kind,
                              'created_at': at.strftime('%Y-%m-%dT%H:%M:%SZ'), 'text': text, 'metadata': metadata})
        return len(self.messages) - 1

    def user(self, text, hours=0):
        return self.add('user', 'text', text, hours=hours)

    def say(self, text):
        return self.add('assistant', 'text', text)

    def call(self, cmd, tool_id=''):
        extra = {'tool_id': tool_id, 'tool_name': 'exec_command'} if tool_id else {}
        return self.add('assistant', 'tool', 'exec_command\n' + json.dumps({'cmd': cmd}, ensure_ascii=False), **extra)

    def run(self, cmd, output):
        """A call followed by its output; returns the call's ordinal."""
        call = self.call(cmd)
        self.add('tool', 'tool', output)
        return call


def exit_json(code, output=''):
    return json.dumps({'output': output, 'metadata': {'exit_code': code, 'duration_seconds': 0.1}})


class FixtureSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(tempfile.mkdtemp(prefix='al brief rules ')).resolve()
        cls.addClassCleanup(remove_tree, base)
        store = LibraryStore(base / 'home')
        cls.messages = load_messages(store, *fixtures.build_session_library(store))
        cls.tasks = brief_rules.segment_tasks(cls.messages)

    def test_injected_referenced_chatgpt_block_is_not_a_task(self):
        self.assertTrue(brief_rules.is_injected(fixtures.REFERENCED))
        for text in ('# Context from my IDE setup:\n\n## Active file: demo.py\n', '# AGENTS.md instructions for /demo\n\nBe brief.',
                     '<environment_context>\n  <cwd>/demo</cwd>\n</environment_context>',
                     '<command-name>/clear</command-name>\n<command-args></command-args>'):
            self.assertTrue(brief_rules.is_injected(text), text)
        for text in ('帮我在这台 Mac 上安装 ideviceinstaller', 'Use <b> for bold text', '## Notes\nplease review'):
            self.assertFalse(brief_rules.is_injected(text), text)
        self.assertEqual(self.tasks[0]['request_ordinal'], O['task1_request'])
        for task in self.tasks:
            self.assertNotIn(O['referenced_block'], task['user_ordinals'])
            self.assertGreater(task['start'], O['referenced_block'])

    def test_segments_four_tasks(self):
        self.assertEqual([(t['index'], t['start'], t['end'], t['request_ordinal']) for t in self.tasks],
                         [(0, 3, 7, 3), (1, 8, 19, 8), (2, 20, 28, 20), (3, 29, 30, 29)])
        self.assertEqual([t['outcome_ordinal'] for t in self.tasks],
                         [7, O['task2_outcome'], O['task3_outcome'], O['task4_outcome']])
        self.assertEqual([t['request'] for t in self.tasks], [self.messages[t['request_ordinal']]['text'] for t in self.tasks])
        self.assertEqual(self.tasks[2]['request'], '再帮我重签一下')  # the bare wording
        self.assertEqual(self.tasks[2]['outcome'], self.messages[O['task3_outcome']]['text'])
        self.assertEqual([(t['started_at'], t['ended_at']) for t in self.tasks],
                         [('2026-03-02T09:05:00Z', '2026-03-02T09:08:00Z'), ('2026-03-03T14:00:00Z', '2026-03-03T14:09:00Z'),
                          ('2026-03-10T20:00:00Z', '2026-03-10T20:07:00Z'), ('2026-03-11T10:00:00Z', '2026-03-11T10:02:00Z')])
        self.assertEqual(self.tasks[0]['commands'], ['brew install ideviceinstaller'])

    def test_short_followups_do_not_split(self):
        self.assertEqual(self.tasks[1]['user_ordinals'], [O['task2_request'], O['correction']])
        self.assertEqual(self.tasks[2]['user_ordinals'], [O['task3_request'], O['task3_followup']])
        s = Synthetic()
        first = s.user('请把 parser 模块里的日期解析改成支持 ISO 8601 格式，并补上对应的单元测试，测试要覆盖时区。')
        s.say('已修改，ISO 8601 日期解析和时区测试都加上了。')
        followups = [
            s.user('不对，测试失败了，你再看看'),  # ≤ 40 characters, a minute later
            # Short texts that open like a follow-up never start a task, even after a long pause.
            s.user('好的', hours=8), s.user('继续', hours=8), s.user('可以，就这样', hours=8),
            s.user('OK, go on', hours=8), s.user('yes', hours=8),
        ]
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['user_ordinals'] for t in tasks], [[first] + followups])
        # "ok"/"yes" count only as whole words: a short "yesterday …" after a pause is a new request.
        new = s.user('yesterday 的构建又失败了', hours=8)
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [first, new])

    def test_acknowledgement_keeps_the_assistants_text_for_a_long_followup(self):
        for ack in ('谢谢', 'Thanks!', '多谢', '收到', '明白了', '知道了', '嗯', '太好了', '完美', 'thank you', 'Got it', 'understood', 'sure', 'cool',
                    'Great, thank you', 'perfect'):
            s = Synthetic()
            first = s.user('请把 parser 模块里的日期解析改成支持 ISO 8601 格式，并补上对应的单元测试。')
            s.say('已修改。注意 timezone 的 offset 解析仍然依赖 fixture 里的 localtime 设置，需要你确认 pytest 的 tzdata 配置。')
            thanks = s.user(ack)
            followup = s.user('关于 timezone offset 的 fixture localtime 设置，我确认了 pytest 的 tzdata 配置没有问题，接下来该改哪里？不用再解释一遍。')
            tasks = brief_rules.segment_tasks(s.messages)
            self.assertEqual([t['user_ordinals'] for t in tasks], [[first, thanks, followup]], ack)
        s = Synthetic()
        first = s.user('请把 parser 模块里的日期解析改成支持 ISO 8601 格式，并补上对应的单元测试。')
        s.say('已修改。注意 timezone 的 offset 解析仍然依赖 fixture 里的 localtime 设置。')
        s.user('谢谢')
        new = s.user('另外帮我写一份关于季度销售报表的汇总脚本，读取 csv 文件并输出每个地区的合计金额。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [first, new])

    def test_long_followup_sharing_task_words_does_not_split(self):
        # Ruling 9A: without a long pause, a long text starts a task only if it shares < 2 topic tokens
        # with the task's request, the owner's previous message and each of the assistant's latest texts (F4: not commands).
        s = Synthetic()
        resign = s.user('再帮我重签一下')
        s.say('按上次的 Demo 处理：先确认手机已连接。')
        s.run('idevice_id -l', exit_json(1, 'ERROR: No device found!\n'))
        s.say('没有检测到设备。请用数据线把 iPhone 连到这台 Mac，解锁手机，并在手机上点“信任此电脑”，然后告诉我。')
        followup = s.user('iPhone 已经用数据线连到 Mac 上了，手机也解锁了，信任此电脑也点了，然后呢，设备还是检测不到吗？')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['user_ordinals'] for t in tasks], [[resign, followup]])

    def test_reviewer_followup_stays_and_bare_resign_links(self):
        # probe5d: a bare re-sign, a failed device check, then a 48-character question that shares only
        # 手机/机已 with the task; and the bare reply "按上次的 Demo 处理" still links the re-sign.
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        write = s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已签名并安装。')
        resign = s.user('再帮我重签一下', hours=200)
        s.say('按上次的 Demo 处理：先确认手机已连接。')
        s.run('idevice_id -l', exit_json(1, 'ERROR: No device found!\n'))
        s.say('没有检测到设备。')
        question = s.user('手机已经用数据线连上了，也解锁了，但是电脑上弹出的信任此电脑我点了好几次都没反应，你看看怎么办？')
        s.say('请重新插拔数据线。')
        done = s.user('好了')
        run = s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已重新签名并安装。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([(t['request_ordinal'], t['recurring_of']) for t in tasks], [(0, None), (resign, 0)])
        self.assertEqual(tasks[1]['user_ordinals'], [resign, question, done])
        self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[1], tasks), [
            {'ordinal': run, 'command': 'python3 work/sign.py /demo/Downloads/demo.ipa'},
            {'ordinal': write, 'script_path': 'work/sign.py', 'content': "print('sign')\n"}])

    def test_procedure_leaves_out_read_only_calls_and_keeps_the_newest_steps(self):
        s = Synthetic()
        s.user('请把 parser 模块的日期解析改成支持 ISO 8601，并补上对应的单元测试，测试要覆盖时区。')
        write = s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        for n in range(30):  # Claude Code tools that only read, and read-only shell commands
            name, arguments = ('Read', {'file_path': f'/demo/parser/m{n}.py'}) if n % 2 else ('Grep', {'pattern': 'TODO'})
            s.add('assistant', 'tool', name + '\n' + json.dumps(arguments), tool_id=f'r{n}', tool_name=name)
            s.add('tool', 'tool', 'fictional file text', tool_id=f'r{n}')
        for command in ('ls -la work', 'cat work/notes.txt', "sed -n '1,40p' work/a.py", 'grep -rn TODO . | head -5', 'cd work && pwd',
                        'echo done', 'find . -name "*.py"', 'wc -l work/a.py 2>/dev/null', 'rg parse src | tail -3'):
            s.run(command, exit_json(0, 'fictional output\n'))
        kept = [s.run(command, exit_json(0)) for command in (
            "sed -i 's/a/b/' work/a.py", 'echo x > work/flag.txt', 'find . -name "*.pyc" -delete')]
        runs = [s.run(f'python3 work/step{n}.py', exit_json(0, 'ok\n')) for n in range(10)]
        signed = s.run('python3 work/sign.py demo.ipa', exit_json(0, 'ok\n'))
        s.say('已完成。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual(len(tasks), 1)
        procedure = brief_rules.extract_procedure(s.messages, tasks[0], tasks)
        steps = [step['ordinal'] for step in procedure if 'command' in step]
        self.assertEqual(steps, [*kept[2:], *runs, signed])  # the newest 12 relevant steps, none of them read-only
        self.assertEqual(procedure[0], {'ordinal': write, 'earlier': 3, 'last': kept[1]})  # write, sed -i, echo >
        self.assertEqual(procedure[-1], {'ordinal': write, 'script_path': 'work/sign.py', 'content': "print('sign')\n"})

    def test_a_script_run_before_the_newest_steps_is_still_recovered(self):
        # The run of /demo/sign.sh is not among the 12 listed steps, but its script is the procedure's core.
        s = Synthetic()
        s.user('帮我把手机上这个 demo ipa 自签一下，签好以后装到手机上。')
        script = '#!/bin/bash\nset -e\nzsign -k /demo/certs/dev.p12 -o /demo/out.ipa /demo/in.ipa\n'
        write = s.run("cat > /demo/sign.sh <<'EOF'\n" + script + 'EOF', exit_json(0))
        run = s.run('bash /demo/sign.sh', exit_json(0, 'signed\n'))
        others = [s.run(f'ideviceinstaller -i /demo/out{n}.ipa', exit_json(0, 'Install: Complete\n')) for n in range(30)]
        s.say('已自签并安装到手机。')
        tasks = brief_rules.segment_tasks(s.messages)
        procedure = brief_rules.extract_procedure(s.messages, tasks[0], tasks)
        self.assertEqual([step['ordinal'] for step in procedure if 'command' in step], others[-12:])
        self.assertEqual(procedure[0], {'ordinal': write, 'earlier': 20, 'last': others[17]})
        self.assertNotIn(run, [step['ordinal'] for step in procedure if 'command' in step])
        self.assertEqual(procedure[-1], {'ordinal': write, 'script_path': '/demo/sign.sh', 'content': script})

    def test_new_long_request_minutes_later_starts_a_task(self):
        # Ruling 9A: a new request right after a finished task shares < 2 topic tokens (only "iphone").
        s = Synthetic()
        s.user('再帮我重签一下')
        s.say('按上次的 Demo 处理：运行 work/sign.py 重新签名并安装到 iPhone。')
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已重新签名并安装到你的 iPhone。')
        shortcut = s.user('帮我在 iPhone 上新建一个快捷指令：每天早上 8 点提醒我喝水，周末不用提醒，做好告诉我。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [0, shortcut])

    def test_new_request_with_new_topic_starts_task_despite_shared_device_words(self):
        # F4: after a finished re-sign, a long new request shared only iPhone, 手机, 电脑 and a number with
        # the task text. Device words and numbers say which machine, not which task.
        s = Synthetic()
        resign = s.user('再帮我重签一下')
        s.say('按上次的 Demo 处理：先确认 iPhone 已连接到这台电脑。')
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa --slot 2', exit_json(0, 'ok\n'))
        s.say('已重新签名并安装到你的 iPhone，有效期 7 天。手机上现在就可以打开，电脑这边的 2 个后台服务也已关闭。')
        shortcut = s.user('你在我的 iPhone 上帮我新建一个快捷指令吧：名字叫“开灯”，点一下就让家里的 2 号台灯亮起来，手机锁屏时也能用，电脑不用开着。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [resign, shortcut])
        # The device words come in both languages; none of them (nor a number) tells tasks apart.
        self.assertEqual(brief_rules._telling_tokens('安卓 Android，平板 tablet，笔记本 laptop，电脑 computers，手机 phone，设备 device 2'), set())
        # While the task's latest tool call has failed, the device is the topic: the same words keep an answer in the task.
        s = Synthetic()
        resign = s.user('再帮我重签一下')
        s.say('按上次的 Demo 处理：先确认 iPhone 已连接到这台电脑。')
        s.run('idevice_id -l', exit_json(1, 'ERROR: No device found!\n'))
        s.say('没有检测到 iPhone。请把手机连到电脑上，解锁以后告诉我。')
        answer = s.user('手机已经连到电脑上了，iPhone 也解锁了，屏幕一直亮着，你再看看现在能不能检测到？')
        self.assertEqual([t['user_ordinals'] for t in brief_rules.segment_tasks(s.messages)], [[resign, answer]])

    def test_tool_commands_do_not_tie_a_new_request_to_the_task(self):
        # F4: the only words a new request shared with the task were a folder path and numbers in the task's
        # tool commands. The owner answers what was said, so the owner's and the assistant's texts are compared, not commands.
        s = Synthetic()
        first = s.user('菜单栏上能不能一直显示当前的网速？帮我想个办法，最好不用装收费软件。')
        s.run('ls /demo/Downloads/tools-1.4 && cp -R /demo/Downloads/tools-1.4/netbar.app /demo/Applications/', exit_json(0))
        s.say('可以：我装了一个免费的菜单栏小工具，现在网速会一直显示在右上角。')
        new = s.user('换这个包试试 /demo/Downloads/demoapp-1.4.2.ipa，帮我把它装到 iPad 上好吗？')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [first, new])
        # The owner's own earlier words count: a follow-up that repeats them stays, though no assistant text has them.
        s = Synthetic()
        first = s.user('帮我写一个脚本，把 /demo/notes 里的 Markdown 笔记转成 PDF，放到 /demo/export 文件夹。')
        s.run('python3 work/convert.py /demo/notes /demo/export', exit_json(0))
        detail = s.user('转成 PDF 的时候页边距设成 2 厘米，正文用宋体小四号，代码块要保留等宽字体和语法高亮。')
        s.say('好的，已经按这些格式调整了脚本，再转换一次。')
        again = s.user('页边距改成 2.5 厘米，宋体小四号的正文行距设成 1.5 倍，页眉加上标题，页脚放页码。')
        self.assertEqual([t['user_ordinals'] for t in brief_rules.segment_tasks(s.messages)], [[first, detail, again]])

    def test_words_scattered_over_several_texts_do_not_keep_a_new_request(self):
        # F4: a long new request shared one word with one assistant text (连接) and another with a later one
        # (控制). A follow-up takes up the words of one thing said; words scattered over the task's texts are chance.
        s = Synthetic()
        resign = s.user('帮我把 /demo/Downloads/demo.ipa 重新签名以后装上，证书用上次那个。')
        s.say('先检查一下数据线是否已连接。')
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已重新签名并安装好，后台的控制进程也已经停掉。')
        speaker = s.user('你能控制家里的智能音箱吗？帮我写一个快捷指令，下班到家时连接音箱并播放今天的新闻，音量调到一半。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [resign, speaker])
        # Two words of one text keep a follow-up in the task.
        s = Synthetic()
        resign = s.user('帮我把 /demo/Downloads/demo.ipa 重新签名以后装上，证书用上次那个。')
        s.say('已重新签名并安装好。签名用的证书下个月 3 号到期，到期前要续签。')
        renew = s.user('证书到期以后怎么续签？续签需要我准备哪些东西，大概要多久，费用是多少？')
        self.assertEqual([t['user_ordinals'] for t in brief_rules.segment_tasks(s.messages)], [[resign, renew]])

    def test_short_replies_keep_the_assistant_texts_they_answer(self):
        # F4 fix round 1: an acknowledgement (好的, ok thanks) or a short question does not move the owner on: the next long
        # message may still answer what the assistant said before it.
        s = Synthetic()  # A: "好的", then a decision about the two folders the assistant listed
        s.user('帮我看看服务器 /demo/srv 的磁盘为什么满了，找出最占地方的目录。')
        s.run('du -sh /demo/srv/*', exit_json(0, '38G logs\n25G backup\n'))
        s.say('最占地方的是日志目录 /demo/srv/logs（38 GB）和备份目录 /demo/srv/backup（25 GB）。删哪些需要你决定。')
        s.user('好的')
        s.say('好，我等你的决定。')
        s.user('我问过同事了，日志目录里三个月以前的文件可以直接删掉，备份目录压缩一下留着就行，别的都不要动。')
        cases = [('A', s.messages)]
        s = Synthetic()  # B: a short question, then a follow-up about the other cause in the same answer
        s.user('帮我看看网站 demo.example 为什么打开这么慢，先别改代码，只要告诉我原因。')
        s.say('原因有两个：首页图片太大，每张都超过 5 MB，所以加载慢；另外 HTTPS 证书没配置，浏览器会先提示不安全。')
        s.user('为什么证书没配置？')
        s.say('证书已经申请了，但还没有安装到服务器上。')
        s.user('先不管证书。首页图片那个问题怎么解决？能不能把图片压缩一下，加载快一点，最好不影响清晰度。')
        cases.append(('B', s.messages))
        s = Synthetic()  # C (en): "ok thanks", then a question about what the earlier answer said
        s.user('Please set up alert emails for the demo monitoring app.')
        s.run('python3 work/alerts.py --setup', exit_json(0))
        s.say('Done: alerts now go out through the SMTP relay on port 587. The SMTP password lives in the demo vault, not in the app config.')
        s.user('ok thanks')
        s.say('You are welcome.')
        s.user('Where would I find the SMTP password again, in case I need to change it later?')
        cases.append(('C', s.messages))
        for name, messages in cases:
            with self.subTest(name):
                self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(messages)], [0])

    def test_command_words_or_a_new_topic_still_start_a_task(self):
        # D (the accepted trade-off of not comparing commands): a follow-up whose only shared words (ffmpeg, crf) were in a
        # command starts a task. E (control): after "好的", a request on a new topic starts a task.
        s = Synthetic()
        s.user('帮我把 /demo/videos 里的录像转成 mp4，体积尽量小。')
        s.run('ffmpeg -i /demo/videos/a.mov -c:v libx264 -crf 28 /demo/out/a.mp4', exit_json(0))
        s.say('转好了，放在 /demo/out 里，比原来小了一半左右。')
        crf = s.user('用 ffmpeg 的时候 crf 能不能再调高一点，比如 32，音轨也去掉，声音完全用不着。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [0, crf])
        s = Synthetic()
        s.user('帮我看看服务器 /demo/srv 的磁盘为什么满了，找出最占地方的目录。')
        s.say('最占地方的是日志目录 /demo/srv/logs 和备份目录 /demo/srv/backup。删哪些需要你决定。')
        s.user('好的')
        s.say('好，我等你的决定。')
        letter = s.user('另外帮我写一封邮件给房东，说明下个月的房租会晚三天交，语气礼貌一些，写好以后先发给我看看。')
        self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [0, letter])

    def test_follow_ups_naming_command_values_stay_in_the_task(self):
        # Final review I1: a long follow-up or correction that names a path or a --flag of the task's latest commands, or is
        # shaped like a correction (不要/改成/改到/instead of …) and names a path or flag, stays in its task.
        follow_ups = [
            '不要用 /demo/data/v1/params.nc，改成 /demo/data/v2/params.nc',
            '改成用 /demo/data/v2/params.nc 再跑一遍所有站点，跑完后把结果汇总一下发给我',
            'use /demo/data/v2/params.nc instead of /demo/data/v1/params.nc and rerun every station',
            'the --station s3 run looks wrong, rerun it with --params /demo/data/v2/params.nc please',
            '把 --out 改到 /demo/out/basin2，其它参数不变，然后重新跑所有站点',
        ]
        for follow_up in follow_ups:
            with self.subTest(follow_up=follow_up):
                s = Synthetic()
                first = s.user('帮我把 VIC 模型的批量运行脚本改好，跑通示例流域几个站的模拟。')
                s.say('好的，我先改参数读取部分，再逐个站点运行。')
                for station in range(3):
                    s.run(f'python3 /demo/tools/run_basin.py --station s{station} --params /demo/data/v1/params.nc '
                          f'--out /demo/out/basin/s{station}', exit_json(0))
                    s.say(f'站点 s{station} 已跑通，NSE 为 0.8{station}。')
                later = s.user(follow_up)
                s.run('python3 /demo/tools/run_basin.py --station s0 --params /demo/data/v2/params.nc --out /demo/out/basin/s0',
                      exit_json(0))
                s.say('已改用新参数重新运行。')
                self.assertEqual([t['user_ordinals'] for t in brief_rules.segment_tasks(s.messages)], [[first, later]])

    def test_a_path_of_the_commands_must_match_whole(self):
        # Only the exact path counts: a new request naming another file in a folder the commands used, or the folder alone
        # inside a longer command path, still starts a task (as in the case above).
        for new_request in ('换这个包试试 /demo/Downloads/demoapp-1.4.2.ipa，帮我把它装到 iPad 上好吗？',
                            '帮我把 /demo/Downloads 里所有的 PDF 按作者名重新命名一遍，改完之后告诉我一声，谢谢你了。'):
            with self.subTest(new_request=new_request):
                s = Synthetic()
                first = s.user('菜单栏上能不能一直显示当前的网速？帮我想个办法，最好不用装收费软件。')
                s.run('cp -R /demo/Downloads/tools-1.4/netbar.app /demo/Applications/', exit_json(0))
                s.say('可以：我装了一个免费的菜单栏小工具，现在网速会一直显示在右上角。')
                new = s.user(new_request)
                self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [first, new])

    def test_recurring_link_needs_real_overlap(self):
        # F4: an "again" request whose only word in common with an older task is a device name does not repeat that task.
        s = Synthetic()
        photos = s.user('帮我把 iPhone 里的照片备份到移动硬盘 /Volumes/Demo，按月份分文件夹，完成后报告张数。')
        s.run('rsync -a /demo/photos/ /Volumes/Demo/photos/', exit_json(0))
        s.say('已备份 2,048 张照片。')
        alarm = s.user('再帮我在 iPhone 上设一个每天早上 7 点的闹钟，周末不响。', hours=30)
        s.say('好的，和上次一样，我先检查 iPhone 的连接。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([(t['request_ordinal'], t['recurring_of']) for t in tasks], [(photos, None), (alarm, None)])
        # One real topic word is still enough (the bare reply "按上次的 Demo 处理" names only the folder's "demo").
        s.user('再帮我备份一下 iPhone 的照片', hours=30)
        s.say('按上次的 Demo 处理')
        self.assertEqual([t['recurring_of'] for t in brief_rules.segment_tasks(s.messages)], [None, None, 0])

    def test_unrelated_requests_sharing_only_phrasing_split(self):
        # Ruling 10 (the reviewer's merged pairs): the owner's habitual phrasing (…之后告诉我一声, 帮我看一下,
        # 这个项目, "me that") must not count as shared topic words.
        pairs = [
            ('帮我把桌面上的截图整理到一个文件夹里，按拍摄日期分好，整理好之后告诉我一声，谢谢。', 'mv ~/Desktop/*.png ~/Desktop/shots/',
             '已整理好，共 35 张截图，放在 ~/Desktop/shots。', '帮我把下载目录里的 PDF 文件按作者的名字重新命名一遍，改完之后告诉我一声，谢谢你了。'),
            ('帮我看一下为什么 Python 脚本跑不起来，报错信息我贴在下面了，帮我找一下原因并修好它。', 'pip install requests',
             '原因是缺少 requests 依赖，我已经安装好了，脚本现在可以正常运行。', '帮我写一封邮件给房东，说明下个月的房租会晚三天交，语气礼貌一些，写好之后发给我看一下。'),
            ('帮我把这个项目的 README 翻译成英文，保持原来的格式和标题层级，翻译好之后放到 README_en.md 里。', "cat > README_en.md <<'EOF'\n# Demo\nEOF",
             '翻译好了，已保存为 README_en.md，格式和标题层级保持不变。', '帮我统计一下这个项目里每个目录下的代码行数，按行数从多到少排个序，结果写到一个文件里给我。'),
            ('Please fix the failing unit test in parser.py so that it handles ISO dates with timezones correctly.', 'python3 -m pytest tests/test_parser.py',
             'I fixed the date parser so that it now accepts timezone offsets, and the unit test passes. Let me know if you want me to add more tests.',
             'Can you write me a short email to my landlord saying that the rent will be three days late this month?'),
        ]
        for previous, command, reply, new in pairs:
            with self.subTest(new=new):
                s = Synthetic()
                s.user(previous)
                s.run(command, exit_json(0))
                s.say(reply)
                second = s.user(new)  # a minute later, no pause
                self.assertEqual([t['request_ordinal'] for t in brief_rules.segment_tasks(s.messages)], [0, second])

    def test_haojiu_opener_is_not_an_acknowledgement(self):
        # Ruling 10: 好久/好像/好多 are not "好" (OK); "好久没用了，再帮我重签一下" weeks later is a new request.
        s = Synthetic()
        install = s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已签名并安装 demo.ipa。')
        resign = s.user('好久没用了，再帮我重签一下', hours=500)
        s.say('按上次的 Demo 处理')
        expired = s.user('好像签名又过期了', hours=200)
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([(t['request_ordinal'], t['recurring_of']) for t in tasks], [(install, None), (resign, 0), (expired, None)])
        self.assertFalse({'处理', '签名', 'demoapp', '项目'} & brief_rules.COMMON_BIGRAMS)  # topic words stay

    def test_topic_tokens_leave_out_habitual_wording_and_single_characters(self):
        # The owner's habitual wording says nothing about a task; one CJK character alone is never a topic.
        self.assertEqual(brief_rules.topic_tokens('确认一下，继续完成，弄好了'), set())
        self.assertEqual(brief_rules.topic_tokens('把 demo 装到 iPhone 上'), {'demo', '装到', 'iphone'})
        self.assertEqual(brief_rules.topic_tokens('再帮我重签一下'), {'我重', '重签'})
        # A bigram ending in 一 only joins a verb to 一下/一次: 上传一下 → 上传, not 传一.
        for request, expected in (('上传一下', {'上传'}), ('同步一下', {'同步'}), ('运行一下', {'运行'}), ('部署一次', {'部署'})):
            self.assertEqual(brief_rules.topic_tokens(request), expected, request)

    def test_topic_shift_or_long_gap_starts_a_task(self):
        s = Synthetic()
        first = s.user('请把 parser 模块里的日期解析改成支持 ISO 8601 格式，并补上对应的单元测试，测试要覆盖时区。')
        s.say('已修改。')
        similar = s.user('parser 模块里的日期解析还要支持 ISO 8601 的周日期格式，单元测试也要覆盖时区和周日期。')
        shift = s.user('帮我写一封邮件给房东，说明下个月的房租会晚三天交，语气礼貌一些，顺便问一下热水器什么时候修。')
        s.say('邮件草稿如下。')
        later = s.user('帮我写一封邮件给房东，说明下个月的房租会晚三天交，语气礼貌一些，顺便问一下热水器什么时候修。', hours=7)
        # Ruling 7.7: an opener such as 好/可以 marks only short texts; a long one is judged by content and pause.
        opener = s.user('好久没整理照片了，帮我把相册里重复的照片找出来，按拍摄日期分好文件夹，再列个清单给我。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['request_ordinal'] for t in tasks], [first, shift, later, opener])
        self.assertEqual(tasks[0]['user_ordinals'], [first, similar])

    def test_gap_clock_ignores_system_context_records(self):
        # Ruling 7.1: Codex writes context records when a session resumes; they must not hide the pause.
        s = Synthetic()
        install = s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'Installed\n'))
        s.say('已签名并安装 demo.ipa。')
        s.add('system', 'context', '<environment_context>\n  <cwd>/demo</cwd>\n</environment_context>', hours=500)
        s.add('system', 'metadata', '{"resumed": true}')
        resign = s.user('再帮我重签一下')
        s.say('按上次的 Demo 处理')  # probe5 #2: the bare reply shares only "demo" with the install task
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([(t['request_ordinal'], t['recurring_of']) for t in tasks], [(install, None), (resign, 0)])

    def test_long_opener_request_after_long_gap_starts_recurring_task(self):
        # Ruling 7.7, the reviewer's case: a long request that starts with 可以 is not a follow-up.
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        s.run('python3 work/sign.py x', exit_json(0))
        s.say('done')
        s.user('新建一个快捷指令：每天早上 8 点提醒我喝水，同时把喝水记录追加到备忘录的“健康”笔记里。', hours=20)
        s.say('快捷指令已建好。')
        again = s.user('可以帮我再自签一下手机上的 demo.ipa 吗？证书又过期了，装到同一台 iPhone 上就行，谢谢。', hours=500)
        s.say('按上次的 Demo 处理')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([(t['request_ordinal'], t['recurring_of']) for t in tasks][-1], (again, 0))

    def test_short_request_after_long_gap_starts_recurring_task(self):
        # Ruling 6a: a bare 7-character "再帮我重签一下" days later, after an unrelated task.
        s = Synthetic()
        install = s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'Installed\n'))
        s.say('已签名并安装 demo.ipa。')
        shortcut = s.user('新建一个快捷指令：每天早上 8 点提醒我喝水，同时把喝水记录追加到备忘录的“健康”笔记里。', hours=20)
        s.say('快捷指令已建好。')
        settled = [s.user('好的', hours=10), s.user('OK 那就这样', hours=10)]  # follow-up openers never start a task
        resign = s.user('再帮我重签一下', hours=72)
        s.say('按上次的 Demo 处理：运行 work/sign.py 重新签名并安装。')
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'Installed\n'))
        retry = s.user('再试一次')  # short and a minute later: a follow-up
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['request_ordinal'] for t in tasks], [install, shortcut, resign])
        self.assertEqual([t['user_ordinals'] for t in tasks[1:]], [[shortcut] + settled, [resign, retry]])
        self.assertEqual([t['recurring_of'] for t in tasks], [None, None, 0])

    def test_recurring_resign_links_to_install_task(self):
        self.assertEqual([t['recurring_of'] for t in self.tasks], [None, None, 1, None])
        s = Synthetic()
        s.user('帮我把 notes 目录备份到移动硬盘 /Volumes/Demo，用 rsync，保留权限和时间戳，完成后报告文件数量。')
        s.run('rsync -a notes/ /Volumes/Demo/notes/', exit_json(0))
        s.say('已备份 812 个文件。')
        s.user('帮我检查一下这台电脑上 Python 的版本，以及 pip 安装的包里有哪些可以升级，列个清单给我。', hours=8)
        s.say('当前是 Python 3.12，可升级的包如下。')
        s.user('再帮我备份一下 notes 目录，还是放到那块移动硬盘上，和之前一样就行，谢谢，辛苦你了。', hours=30)
        s.say('按上次的 rsync 方式把 notes 备份到 /Volumes/Demo。')
        # Both markers are needed: "再…" whose reply does not say "上次" is not recurring.
        s.user('再帮我检查一下 Python 版本吧，我刚刚又装了几个新包，想看看现在哪些包可以升级。', hours=9)
        s.say('好的，正在检查。')
        self.assertEqual([t['recurring_of'] for t in brief_rules.segment_tasks(s.messages)], [None, None, 0, None])

    def test_conjunction_zai_and_function_words_are_not_recurring(self):
        # The nginx "先…再…" request has no request-level marker; the train-ticket request has both markers
        # but shares only function bigrams (帮我, 一下) with the earlier disk task (Ruling 9B).
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        s.run("cat > work/sign.py <<'EOF'\nprint('sign')\nEOF", exit_json(0))
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0, 'ok\n'))
        s.say('已签名并安装。')
        s.user('帮我先把服务器上的 nginx 日志下载下来，再统计一下每个小时的 500 错误数量，做成一张表。', hours=30)
        s.say('好的，和上次查日志一样，我先看一下日志目录。')
        s.run('scp demo:/var/log/nginx/access.log .', exit_json(0))
        s.run('python3 count.py access.log', exit_json(0, 'table\n'))
        s.say('表格已生成。')
        s.user('帮我看一下这台 Mac 的磁盘空间还剩多少，顺便把下载目录里超过一个月的文件列出来。', hours=30)
        s.run('df -h', exit_json(0, '50%\n'))
        s.run('find ~/Downloads -mtime +30', exit_json(0, 'old.zip\n'))
        s.say('还剩 120 GB，超过一个月的文件如下。')
        s.user('再帮我订一下明天的高铁票，时间你看着办，二等座就行，谢谢。', hours=30)
        s.say('好的，和上次一样我先查一下车次。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['recurring_of'] for t in tasks], [None, None, None, None])
        self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[0], tasks)[-1]['script_path'], 'work/sign.py')

    def test_chinese_request_matches_recurring_resign_task(self):
        for request in ('更新一下手机上这个 demo ipa', '把iPhone里那个ipa更新一下'):
            ranking = brief_rules.match_request(self.tasks, request)
            scores = dict(ranking)
            self.assertEqual(sorted(scores), [0, 1, 2, 3])
            self.assertEqual([index for index, _ in ranking[:2]], [2, 1], request)  # the re-sign chain; tie → most recent
            self.assertEqual(scores[2], scores[1])
            self.assertGreater(scores[2], scores[3], request)  # not the newest task
            self.assertEqual([score for _, score in ranking], sorted(scores.values(), reverse=True))

    def test_coverage_ranks_large_resign_chain_above_small_iphone_task(self):
        # Ruling 6b: a re-sign chain with many commands must not lose to a small newest task that mentions iPhone.
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，用开发者证书重新签名后再安装。')
        for k in range(60):
            s.run(f'sed -n "1,200p" /demo/projects/iphone-helper/src/module_{k}/handler_{k}.py --check-{k} flag{k}x', exit_json(0))
        s.say('已签名并安装 demo.ipa 到 iPhone。')
        s.user('再帮我重签一下', hours=200)
        s.say('按上次的 demo.ipa 流程处理。')
        s.run('python3 work/sign.py /demo/Downloads/demo.ipa', exit_json(0))
        s.say('已重新签名。')
        s.user('帮我在 iPhone 上新建一个快捷指令：每天早上 8 点提醒我喝水，周末不用提醒，做好告诉我。', hours=20)
        s.say('快捷指令已建好，请在 iPhone 上确认一下。')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['recurring_of'] for t in tasks], [None, 0, None])
        ranking = brief_rules.match_request(tasks, '把 iPhone 里那个 ipa 更新一下')
        self.assertEqual(ranking, [(1, 3 / 8), (0, 3 / 8), (2, 2 / 8)])  # 一下 iphone ipa vs iphone 一下, of 8 tokens
        self.assertEqual(brief_rules.match_request(tasks, ' …!? '), [])  # no tokens, no ranking

    def test_procedure_recovers_sign_script_from_heredoc(self):
        self.assertEqual(brief_rules.extract_procedure(self.messages, self.tasks[2], self.tasks), RESIGN)
        # The original install task is in the same chain: its procedure is the newest successful occurrence's.
        self.assertEqual(brief_rules.extract_procedure(self.messages, self.tasks[1], self.tasks), RESIGN)

    def test_failed_tool_calls_are_not_in_procedure(self):
        procedures = [brief_rules.extract_procedure(self.messages, task, self.tasks) for task in self.tasks]
        ordinals = {item['ordinal'] for procedure in procedures for item in procedure}
        self.assertTrue(ordinals.isdisjoint({O['install_call'], O['device_check_call']}))
        self.assertEqual(procedures[0], [{'ordinal': O['brew_call'], 'command': 'brew install ideviceinstaller'}])
        self.assertEqual(procedures[3], [])
        s = Synthetic()
        s.user('请帮我在测试服务器上跑一遍完整的部署流程，失败的步骤要说明原因，成功的步骤记下来下次复用。')
        good = [s.run('make build', exit_json(0, 'built\n'))]
        for cmd, output in (('make test', 'Traceback (most recent call last):\n  File "t.py"\n'), ('make lint', 'Error: 3 problems'),
                            ('npm run e2e', 'error: browser missing'), ('./deploy.sh', '2 checks failed'),
                            ('make docs', exit_json(2)), ('make pkg', 'Process exited with code 1\nOutput:\n')):
            s.run(cmd, output)
        s.call('make perms')
        s.add('tool', 'tool', 'permission denied', is_error=True)  # Claude-style tool_result error flag
        # Parallel calls pair with their outputs through tool_id, not by position.
        good.append(s.call('make a', 'call-a'))
        s.call('make b', 'call-b')
        s.add('tool', 'tool', exit_json(1), tool_id='call-b')
        s.add('tool', 'tool', exit_json(0, 'done\n'), tool_id='call-a')
        s.call('make never-finished')  # no output at all
        tasks = brief_rules.segment_tasks(s.messages)
        procedure = brief_rules.extract_procedure(s.messages, tasks[0], tasks)
        self.assertEqual(procedure, [{'ordinal': good[0], 'command': 'make build'}, {'ordinal': good[1], 'command': 'make a'}])


class NewToolRecordTests(unittest.TestCase):
    def test_new_tool_records_feed_the_rules(self):
        reads = ("read_file", "list_dir", "ReadFile", "Glob", "Grep", "ReadMediaFile", "list_directory", "glob",
                 "search_file_content", "TodoWrite", "SetTodoList", "write_todos", "todo_write",
                 "read", "grep", "glob", "web_search", "web_fetch", "read_image", "FetchURL", "TodoList")
        for name in reads:
            self.assertTrue(brief_rules.is_read_only(name + "\n" + json.dumps({"path": "/demo/notes.md"})), name)
        self.assertIn("TodoList", brief_rules.TODO_TOOLS)
        for name in ("exec_shell", "task_shell_start", "Shell", "run_shell_command", "bash", "Bash"):
            record = name + "\n" + json.dumps({"command": "ls -la /demo/work", "description": "List"})
            self.assertEqual(brief_rules._command(record), "ls -la /demo/work", name)
            self.assertTrue(brief_rules.is_read_only(record), name)
            write = name + "\n" + json.dumps({"command": "rm -r /demo/work"})
            self.assertEqual(brief_rules._command(write), "rm -r /demo/work", name)
            self.assertFalse(brief_rules.is_read_only(write), name)
        for name in ("write_file", "replace", "edit_file", "WriteFile", "StrReplaceFile"):
            self.assertFalse(brief_rules.is_read_only(name + "\n" + json.dumps({"path": "/demo/notes.md", "content": "x"})), name)


class ProcedureSourceTests(unittest.TestCase):
    def test_procedure_recovers_scripts_from_cat_output_and_apply_patch(self):
        fetch = 'import sys\nif not sys.argv[1:]:\n    print("error: no source given")\nprint("fetched", sys.argv[1:])\n'
        s = Synthetic()
        s.user('帮我写几个整理下载目录的小脚本，放在 /demo/work 下面，写好以后先看一遍内容，再告诉我怎么用。')
        patch = s.run("apply_patch <<'PATCH'\n*** Begin Patch\n*** Add File: tools/report.sh\n+#!/bin/sh\n+echo report\n"
                      "*** End Patch\nPATCH", 'Success. Updated the following files:\nA tools/report.sh\n')
        custom = s.add('assistant', 'tool', 'apply_patch\n*** Begin Patch\n*** Add File: tools/clean.py\n+print("clean")\n*** End Patch')
        s.add('tool', 'tool', 'Success.')
        s.run('cat /demo/work/fetch.py', 'Chunk ID: 7\nWall time: 0.0 seconds\nProcess exited with code 0\nOutput:\n' + fetch)
        shown = s.messages[-1]['ordinal']
        s.run('cat /demo/work/missing.py', exit_json(1, 'cat: /demo/work/missing.py: No such file or directory\n'))
        s.run('rm -rf /demo/work', exit_json(0))  # the scripts are gone; only the history has them
        s.user('现在用之前写好的那几个脚本把下载目录整理一遍，整理完把报告发给我，有问题就停下来问我。', hours=8)
        s.run('cd /demo/work && python3 fetch.py --all', exit_json(0, 'fetched\n'))
        s.run('bash tools/report.sh', exit_json(0, 'report\n'))
        s.run('python3 tools/clean.py', exit_json(0, 'clean\n'))
        s.run('python3 /demo/work/missing.py', exit_json(0))
        long_command = 'printf ' + 'x' * 5000  # not echo: a command that only prints is not a step
        s.run(long_command, exit_json(0))
        tasks = brief_rules.segment_tasks(s.messages)
        procedure = brief_rules.extract_procedure(s.messages, tasks[1], tasks)
        scripts = [(item['ordinal'], item['script_path'], item['content']) for item in procedure if 'script_path' in item]
        self.assertEqual(scripts, [(shown, 'fetch.py', fetch), (patch, 'tools/report.sh', '#!/bin/sh\necho report\n'),
                                   (custom, 'tools/clean.py', 'print("clean")\n')])
        commands = [item['command'] for item in procedure if 'command' in item]
        self.assertEqual(len(commands), 5)
        self.assertEqual(len(commands[-1]), 4000)
        self.assertTrue(long_command.startswith(commands[-1][:-1]) and commands[-1].endswith('…'))


class ProcedureChoiceTests(unittest.TestCase):
    SCRIPT = "import sys\nprint('sign', sys.argv[1])\n"

    def test_failed_newest_attempt_uses_earlier_successful_occurrence(self):
        # Ruling 7.3: the newest attempt ran a trivial step but its sign run failed.
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        write = s.run("cat > work/sign.py <<'EOF'\n" + self.SCRIPT + 'EOF', exit_json(0))
        run = s.run('python3 work/sign.py /demo/x.ipa', exit_json(0, 'ok\n'))
        s.say('done')
        s.user('再帮我重签一下', hours=200)
        s.say('按上次的 Demo 处理：运行 work/sign.py')
        s.run('idevice_id -l', exit_json(0, 'abc\n'))
        s.run('python3 work/sign.py /demo/x.ipa', exit_json(1, 'Traceback (most recent call last):\n'))
        s.say('签名失败了')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual([t['recurring_of'] for t in tasks], [None, 0])
        self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[1], tasks), [
            {'ordinal': write, 'command': "cat > work/sign.py <<'EOF'\n" + self.SCRIPT + 'EOF'},
            {'ordinal': run, 'command': 'python3 work/sign.py /demo/x.ipa'},
            {'ordinal': write, 'script_path': 'work/sign.py', 'content': self.SCRIPT}])

    def test_recovered_script_is_the_version_the_last_run_used(self):
        # Ruling 7.4: two good runs with a rewrite between them → the second version.
        s = Synthetic()
        s.user('帮我写一个签名脚本 work/sign.py，然后运行；如果有问题就改好再跑一遍，最后告诉我结果。谢谢你。')
        s.run("cat > work/sign.py <<'EOF'\nprint('v1')\nEOF", exit_json(0))
        s.run('python3 work/sign.py', exit_json(0, 'v1\n'))
        v2 = s.run("cat > work/sign.py <<'EOF'\nprint('v2')\nEOF", exit_json(0))
        s.run('python3 work/sign.py', exit_json(0, 'v2\n'))
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[0], tasks)[-1],
                         {'ordinal': v2, 'script_path': 'work/sign.py', 'content': "print('v2')\n"})

    def test_script_changed_after_its_source_is_possibly_stale(self):
        # Ruling 7.4: an edit between the recovered copy and the run keeps the item, marked possibly stale.
        edits = [('Edit', {'file_path': '/demo/work/count.py', 'old_string': 'print(1)', 'new_string': 'print(2)'}),
                 ('MultiEdit', {'file_path': '/demo/work/count.py', 'edits': [{'old_string': '1', 'new_string': '2'}]}),
                 ('exec_command', {'cmd': 'echo "print(3)" >> /demo/work/count.py'}),
                 ('exec_command', {'cmd': "sed -i '' 's/1/2/' /demo/work/count.py"}),
                 ('exec_command', {'cmd': 'echo "print(3)" | tee -a /demo/work/count.py'}),
                 ('apply_patch', '*** Begin Patch\n*** Update File: /demo/work/count.py\n@@\n-print(1)\n+print(2)\n*** End Patch')]
        for name, arguments in edits:
            with self.subTest(name=name, arguments=arguments):
                s = Synthetic()
                s.user('帮我写一个统计下载目录文件数量的脚本，放到 /demo/work/count.py，写好后运行一次，把结果告诉我。')
                write = s.add('assistant', 'tool', 'Write\n' + json.dumps({'file_path': '/demo/work/count.py', 'content': 'print(1)\n'}), tool_id='w')
                s.add('tool', 'tool', 'File created', tool_id='w')
                s.add('assistant', 'tool', name + '\n' + (arguments if isinstance(arguments, str) else json.dumps(arguments)), tool_id='e')
                s.add('tool', 'tool', 'edited', tool_id='e')
                s.add('assistant', 'tool', 'Bash\n' + json.dumps({'command': 'python3 /demo/work/count.py'}), tool_id='b')
                s.add('tool', 'tool', '2', tool_id='b')
                tasks = brief_rules.segment_tasks(s.messages)
                self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[0], tasks)[-1],
                                 {'ordinal': write, 'script_path': '/demo/work/count.py', 'content': 'print(1)\n', 'possibly_stale': True})

    def test_shell_argv_commands_are_scanned(self):
        # Ruling 7.6: Codex `shell` calls pass ["bash", "-lc", script]; the script itself is the command.
        s = Synthetic()
        s.user('install demo.ipa：帮我把 /demo/Downloads/demo.ipa 装到我的 iPhone 上，需要的话先用我的证书重新签名。')
        write_script = "cat > work/sign.py <<'EOF'\n" + self.SCRIPT + 'EOF'
        write = s.add('assistant', 'tool', 'shell\n' + json.dumps({'command': ['bash', '-lc', write_script], 'workdir': '/demo'}), tool_id='c1')
        s.add('tool', 'tool', exit_json(0), tool_id='c1')
        run = s.add('assistant', 'tool', 'shell\n' + json.dumps({'command': ['/bin/zsh', '-c', 'python3 work/sign.py /demo/x.ipa']}), tool_id='c2')
        s.add('tool', 'tool', exit_json(0, 'ok\n'), tool_id='c2')
        tasks = brief_rules.segment_tasks(s.messages)
        self.assertEqual(brief_rules.extract_procedure(s.messages, tasks[0], tasks), [
            {'ordinal': write, 'command': write_script}, {'ordinal': run, 'command': 'python3 work/sign.py /demo/x.ipa'},
            {'ordinal': write, 'script_path': 'work/sign.py', 'content': self.SCRIPT}])


class ClaudeCodeWriteTests(unittest.TestCase):
    def test_procedure_recovers_script_from_claude_code_write_tool(self):
        base = Path(tempfile.mkdtemp(prefix='al brief rules claude ')).resolve()
        self.addCleanup(remove_tree, base)
        script = '#!/usr/bin/env python3\nimport os\nimport sys\n\nprint(len(os.listdir(sys.argv[1])), "files")\n'

        def row(n, role, *content):
            return {'type': role, 'uuid': f'demo-write-{n}', 'parentUuid': f'demo-write-{n - 1}' if n else None,
                    'sessionId': 'demo-write-session', 'cwd': '/demo/projects/downloads',
                    'timestamp': f'2026-04-01T09:{n:02d}:00Z', 'message': {'role': role, 'content': list(content)}}
        rows = [
            row(0, 'user', {'type': 'text', 'text': '帮我写一个统计下载目录文件数量的脚本，放到 /demo/work/count.py，写好后运行一次，把结果告诉我。'}),
            row(1, 'assistant', {'type': 'text', 'text': '好的，先写脚本。'},
                {'type': 'tool_use', 'id': 'toolu_write', 'name': 'Write', 'input': {'file_path': '/demo/work/count.py', 'content': script}}),
            row(2, 'user', {'type': 'tool_result', 'tool_use_id': 'toolu_write', 'content': 'File created successfully at: /demo/work/count.py'}),
            row(3, 'assistant', {'type': 'tool_use', 'id': 'toolu_run', 'name': 'Bash',
                                 'input': {'command': 'python3 /demo/work/count.py /demo/Downloads', 'description': 'Count the files'}}),
            row(4, 'user', {'type': 'tool_result', 'tool_use_id': 'toolu_run', 'content': '42 files'}),
            row(5, 'assistant', {'type': 'text', 'text': '下载目录里有 42 个文件。'}),
        ]
        source = base / 'source' / 'demo-write-session.jsonl'
        source.parent.mkdir(parents=True)
        source.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')
        store = LibraryStore(base / 'home')
        library_id = store.create('Fictional Claude Code library')['id']
        import_source(store, library_id, source, 'claude_code')
        with contextlib.closing(store.connect(library_id)) as db:
            session_id = db.execute("SELECT id FROM sessions WHERE native_id='demo-write-session'").fetchone()[0]
        messages = load_messages(store, library_id, session_id)
        write = next(m['ordinal'] for m in messages if m['text'].startswith('Write\n'))
        run = next(m['ordinal'] for m in messages if m['text'].startswith('Bash\n'))
        tasks = brief_rules.segment_tasks(messages)
        procedure = brief_rules.extract_procedure(messages, tasks[0], tasks)
        self.assertIn({'ordinal': run, 'command': 'python3 /demo/work/count.py /demo/Downloads'}, procedure)
        self.assertEqual(procedure[-1], {'ordinal': write, 'script_path': '/demo/work/count.py', 'content': script})


class ScaleTests(unittest.TestCase):
    def test_20k_record_session_runs_in_seconds(self):
        s = Synthetic()
        for i in range(1000):
            original = i - 9 if i % 10 == 9 else i
            if original != i:
                s.user(f'再帮我重新部署一下服务 svc{original}，跟之前一样就行，部署完成后请把结果告诉我，谢谢。', hours=7)
                s.say(f'按上次的 svc{original} 部署流程来。')
                s.run('ls', exit_json(0, 'notes\n'))
            else:
                s.user(f'任务 {i}：为服务 svc{i} 编写部署脚本 deploy{i}.sh，部署到主机 host{i}，并检查日志 log{i} 是否正常。', hours=7)
                s.say(f'好的，开始处理 svc{i}。')
                s.run(f"cat > deploy{i}.sh <<'EOF'\n#!/bin/sh\necho deploy svc{i}\nEOF", 'Output:\n')
            for step in range(7):
                s.run(f'bash deploy{original}.sh --step {step}', exit_json(0, 'ok\n') if step % 3 else 'Traceback (most recent call last):\n')
            s.user('好的，继续')
            s.say(f'svc{original} 已完成。')
        self.assertEqual(len(s.messages), 20000)
        started = time.perf_counter()
        tasks = brief_rules.segment_tasks(s.messages)
        ranking = brief_rules.match_request(tasks, '再部署一下 svc990')
        procedure = brief_rules.extract_procedure(s.messages, tasks[ranking[0][0]], tasks)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(tasks), 1000)
        self.assertEqual(tasks[999]['recurring_of'], 990)
        self.assertEqual([index for index, _ in ranking[:2]], [999, 990])
        self.assertIn({'ordinal': tasks[990]['start'] + 2, 'script_path': 'deploy990.sh', 'content': '#!/bin/sh\necho deploy svc990\n'},
                      procedure)
        self.assertLess(elapsed, 5.0, f'20k-record session took {elapsed:.2f} s')


if __name__ == '__main__':
    unittest.main()
