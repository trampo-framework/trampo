#!/usr/bin/env python3
import base64
import hashlib
import random
import re
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import testenv  # noqa: E402,F401
import mask  # noqa: E402

PW = 'hunter2'
BODY = base64.b64encode(b''.join(hashlib.sha256(bytes([i])).digest() for i in range(24))).decode()
LINES = [BODY[i:i + 64] for i in range(0, len(BODY), 64)]


def key(kind='PRIVATE KEY', lines=LINES, end='\n'):
    return end.join([f'-----BEGIN {kind}-----', *lines, f'-----END {kind}-----'])


class Shown(unittest.TestCase):
    def assertHidden(self, text, kept=(), value=PW):
        out = mask.mask(text)
        self.assertNotIn(value, out, text)
        self.assertIn('<secret>', out, text)
        for word in kept:
            self.assertIn(word, out, text)
        self.assertEqual(mask.mask(out), out, text)


class PrivateKeys(Shown):
    def test_a_key_is_one_secret_from_its_first_line_to_its_last(self):
        for kind in ('PRIVATE KEY', 'RSA PRIVATE KEY', 'OPENSSH PRIVATE KEY', 'ENCRYPTED PRIVATE KEY', 'PGP PRIVATE KEY BLOCK'):
            self.assertEqual(mask.mask(f'before\n{key(kind)}\nafter\n'), 'before\n<secret>\nafter\n', kind)

    def test_a_key_written_on_one_line_or_with_windows_line_ends_is_one_secret(self):
        for end in ('\\n', '\r\n', ' '):
            self.assertEqual(mask.mask(f'a {key(end=end)} b'), 'a <secret> b', repr(end))

    def test_a_key_with_no_last_line_is_masked_to_the_end_and_one_with_no_first_line_from_the_start(self):
        self.assertEqual(mask.mask('before\n' + '\n'.join(key().split('\n')[:-1])), 'before\n<secret>')
        self.assertEqual(mask.mask('\n'.join(key().split('\n')[5:]) + '\nafter'), '<secret>\nafter')

    def test_two_keys_keep_the_text_between_them(self):
        self.assertEqual(mask.mask(f'{key()}\nbetween\n{key()}'), '<secret>\nbetween\n<secret>')

    def test_full_lines_from_the_middle_of_a_key_are_secrets(self):
        for line in LINES:
            self.assertRegex(mask.mask(line), r'\A<(?:secret|path)>\Z', line)

    def test_a_public_key_does_not_take_the_text_after_it(self):
        self.assertTrue(mask.mask(f'{key("PUBLIC KEY")}\nafter it').endswith('\nafter it'))


    def test_a_key_with_four_dashes_is_one_secret(self):
        for kind in ('SSH2 ENCRYPTED PRIVATE KEY', 'PRIVATE KEY'):
            self.assertEqual(mask.mask(f'a\n---- BEGIN {kind} ----\n{LINES[0][:20]}\n---- END {kind} ----\nb'), 'a\n<secret>\nb')

    def test_a_line_of_a_key_is_a_secret_from_40_characters_on(self):
        for size in (40, 50, 63):
            piece = 'Ab1/Zz9+Qw3eRtY7uIoP5aSdFgHj/2lMnBvCxZ0qWeRtYuIoPa/dFgHjKlZxCvB4'[:size]
            self.assertEqual(mask.mask(f'x\n{piece}\ny'), 'x\n<secret>\ny')


class ValueBelowItsLabel(Shown):
    def test_a_first_word_beside_the_label_does_not_show_the_lines_indented_below(self):
        self.assertHidden(f'password: first word\n  {PW}\nuser: bob', ['user: bob'])

    def test_an_open_single_quote_after_other_words_hides_the_lines_below(self):
        self.assertHidden(f"new password: 'first\n  {PW}'\nuser: bob", ['new', 'user: bob'])

    def test_a_carriage_return_before_a_line_is_no_part_of_its_text(self):
        self.assertHidden(f'password:\n\r  two {PW}\nuser: bob', ['user: bob'])

    def test_triple_quotes_that_never_close_hide_the_rest(self):
        self.assertEqual(mask.mask(f'a = 1\npassword = """\nb\n\n{PW}'), 'a = 1\n<secret>')

    def test_what_follows_triple_quotes_on_their_last_line_is_masked(self):
        self.assertHidden(f'password = """\na\n""" + "{PW}"\nuser = 1', ['user = 1'])

    def test_a_list_after_an_empty_line_is_prose(self):
        text = '\n\n- first\n- second\n'
        self.assertEqual(mask.mask('Tokens:' + text), '<secret>' + text)

    def test_an_indented_value_is_masked_and_the_next_key_stays(self):
        for head in ('password: |', 'password: >-', 'password: |2+', 'password:', 'password: # the main one', 'password: !!str |',
                     'password: &main', '"password":', 'db.password =', 'export-token:', 'password: |\r'):
            for lead in ('', '  ', '- '):
                pad = ' ' * len(lead)
                text = f'{lead}{head}\n{pad}  {PW}\n\n{pad}  more {PW}\n{pad}user: bob\n'
                self.assertHidden(text, ['user: bob'])

    def test_a_list_or_a_map_below_a_label_is_masked(self):
        for text in (f'passwords:\n- {PW}\n- b{PW}\nuser: bob', f'secrets:\n  db:\n    main: {PW}\nuser: bob',
                     f'{{\n  "tokens": [\n    "{PW}"\n  ],\n  "user": "bob"\n}}', f'secrets: {{\n  a: {PW}\n}}\nuser: bob'):
            self.assertHidden(text, ['user', 'bob'])

    def test_a_value_in_triple_quotes_is_masked_to_its_closing_quotes(self):
        for q in ('"""', "'''"):
            self.assertHidden(f'password = {q}\n{PW}\nx {PW}\n{q}\nuser = 1', ['user = 1'])

    def test_a_quoted_value_that_goes_on_in_indented_lines_is_masked(self):
        self.assertHidden(f'password: "first\n  {PW}"\nuser: bob', ['user: bob'])

    def test_one_word_right_below_an_empty_label_is_masked(self):
        self.assertHidden(f'Username:\nbob\nPassword:\n{PW}\nWelcome back', ['bob', 'Welcome back'])

    def test_a_label_after_other_words_keeps_them_and_hides_the_lines_below(self):
        for before in ('Admin', 'ERROR 12:30', 'export'):
            self.assertHidden(f'  {before} password:\n    {PW}\n  user: bob', [before, 'user: bob'])

    def test_the_numbers_a_search_or_a_listing_puts_first_do_not_hide_the_indentation(self):
        for a, b, c in (('9:', '10-', '11-'), ('  9\t', ' 10\t', ' 11\t'), ('9-', '10:', '11-')):
            self.assertHidden(f'{a}password: |\n{b}  {PW}\n{c}user: bob', ['user: bob'])

    def test_one_word_below_is_masked_whatever_signs_it_holds(self):
        for word in (f'{PW}=', f'a:{PW}', f'a={PW}', f'"{PW}"', f'!{PW}'):
            self.assertHidden(f'Password:\n{word}\nuser: bob', ['user: bob'])

    def test_the_last_label_of_a_line_decides_about_the_lines_below(self):
        self.assertHidden(f'new DB_PASS: x MYSQL_PWD: |\n  two {PW}\nuser: bob', ['user: bob'])

    def test_a_diff_of_such_a_file_is_masked(self):
        for sign in '+-':
            self.assertHidden(f'{sign}password: |\n{sign}  {PW}\n{sign}user: bob', ['user: bob'])


class NameAndValueApart(Shown):
    def test_all_words_after_a_tag_with_a_secret_name_are_masked(self):
        for text in (f'<entry key="DB_PASS">a {PW}</entry>', f'<entry key="DB_PASS">a "b" {PW}\n'):
            self.assertHidden(text, ['DB_PASS'])

    def test_every_value_after_such_a_tag_is_masked_not_only_the_first(self):
        self.assertHidden(f'<entry key="DB_PASS">first</entry>\n<entry key="API_TOKEN">{PW}</entry>\n<entry key="mode">fast</entry>', ['fast'])

    def test_a_value_of_many_lines_beside_its_name_is_masked(self):
        self.assertHidden(f'- name: DB_PASSWORD\n  value: |\n    a\n    {PW}\n- name: MODE\n  value: fast', ['DB_PASSWORD', 'fast'])

    def test_a_plain_name_before_a_secret_one_on_the_line_does_not_show_it(self):
        self.assertHidden(f'[{{"name": "MODE", "value": "fast"}}, {{"name": "DB_PASSWORD", "value": "{PW}"}}]', ['fast'])

    def test_a_value_beside_a_name_that_says_secret_is_masked(self):
        for text in (f'- name: DB_PASSWORD\n  value: {PW}\n- name: MODE\n  value: fast',
                     f'- name: "DB_PASSWORD"\n  value: "{PW}"\n- name: MODE\n  value: fast',
                     f'{{"Name": "DB_PASSWORD", "Value": "{PW}"}}\n{{"Name": "MODE", "Value": "fast"}}',
                     f'<input type="password" value="{PW}">\n<input type="text" value="fast">',
                     f'<key>password</key>\n<string>{PW}</string>\n<key>mode</key><string>fast</string>',
                     f'<name>db.password</name><value>{PW}</value>\n<name>mode</name><value>fast</value>',
                     f'<password value="{PW}"/>\n<mode value="fast"/>',
                     f'<add key="DbPassword" value="{PW}"/>\n<add key="Mode" value="fast"/>',
                     f'<entry key="db.password">{PW}</entry>\n<entry key="mode">fast</entry>'):
            self.assertHidden(text, ['fast'])


class Elements(Shown):
    def test_what_an_element_with_a_secret_name_holds_is_masked(self):
        for text in (f'<password>{PW}</password>', f'<db:password type="x">{PW}</db:password>', f'<clientSecret>\n  {PW}\n</clientSecret>',
                     f'<secret>{PW}</secret>', f'<credentials><user>x</user><pin>{PW}</pin></credentials>',
                     f'<password><![CDATA[{PW}<x>]]></password>', f'<password>{PW}'):
            self.assertHidden(f'<user>bob</user>{text}\n<mode>fast</mode>', ['<user>bob</user>', '<mode>fast</mode>'])

    def test_the_attributes_of_an_element_with_a_secret_name_are_masked(self):
        for text in (f'<password value="{PW}"></password>', f'<password value="{PW}">x</password>', f'<password value="{PW}">'):
            self.assertHidden(f'{text}\n<mode>fast</mode>', ['<mode>fast</mode>'])

    def test_only_its_own_closing_tag_ends_an_element(self):
        for inner in ('<credentialsId>x</credentialsId>', '<credentials>x</credentials>', '</credentialsId>'):
            self.assertHidden(f'<credentials>{inner}<pin>{PW}</pin></credentials><mode>fast</mode>', ['<mode>fast</mode>'])

    def test_an_element_after_a_placeholder_of_its_name_takes_only_itself(self):
        self.assertEqual(mask.mask(f'give <token> here: <token>{PW}</token>'), 'give <token> here: <token><secret></token>')

    def test_a_placeholder_in_a_usage_line_stays(self):
        for text in ('usage: login <user> <password> [file]', 'send <token> to <host>\nthen stop', 'usage: login <password or token>', 'run `<token>` or "<token>"', '"<secret>" and <secret>; <secret>tail', 'the <secret> was masked'):
            self.assertEqual(mask.mask(text), text)


class ShortValues(Shown):
    def test_a_short_value_behind_a_common_secret_name_is_masked(self):
        for name in ('DB_PASS', 'MYSQL_PWD', 'Pwd', 'SIGNING_KEY', 'ENCRYPTION_KEY', 'AWS_SECRET_ACCESS_KEY', 'accessKey', 'passphrase',
                     'api key', 'db-pass'):
            self.assertHidden(f'{name}={PW}')
            self.assertHidden(f'{name}: {PW}')


class Options(Shown):
    def test_a_value_after_an_option_that_says_secret_is_masked(self):
        for option in ('--password', '--db-token', '-api-key'):
            self.assertHidden(f'login {option} {PW} --user bob', ['login', '--user bob'])


    def test_a_quoted_value_is_masked_to_its_closing_quote(self):
        for q in '"\'':
            self.assertEqual(mask.mask(f'login --password {q}a {PW}{q} -v'), 'login --password <secret> -v')
        self.assertHidden(f'login --password a\\ {PW} -v', ['-v'])

    def test_a_value_that_begins_with_an_ordinary_word_is_masked(self):
        for value in (f'No!{PW}', f'is.{PW}', f'the/{PW}', f'<a>{PW}', f'to"{PW}"'):
            self.assertHidden(f'login --password {value} -v', ['-v'])

    def test_an_option_in_a_sentence_and_a_placeholder_stay(self):
        for text in ('--token flag is ignored', 'it takes no --token now. Then it stops', 'is it --password or, --token?', 'without --token is. Then', 'the --password option is ignored', 'login --password <password> --user <user>'):
            self.assertEqual(mask.mask(text), text)


class MaskedAgain(unittest.TestCase):
    def test_a_masked_text_cut_anywhere_in_its_mark_is_not_masked_again(self):
        for text in (f'login --password {PW}', f'set DB_PASS={PW}', f'the passphrase: {PW}', f'<password>{PW}</password>', f'<password>{PW}'):
            out = mask.mask(text)
            mark = out.index('<secret>')
            for cut in range(mark, mark + 9):
                self.assertEqual(mask.mask(out[:cut]), out[:cut])


    def test_a_value_that_looks_like_a_cut_mark_is_masked_inside_a_text(self):
        for value in ('<', '<sec'):
            self.assertEqual(mask.mask(f'set DB_PASS={value}\nuser=bob'), 'set DB_PASS=<secret>\nuser=bob')


class NothingComesBack(unittest.TestCase):
    def test_a_short_signed_token_is_a_secret(self):
        self.assertEqual(mask.mask('jwt eyJhb.eyJzd.si end'), 'jwt <secret> end')

    WORDS = ['password', 'DB_PASSWORD', 'token', 'api-key', 'client_secret', 'credential', 'Authorization', 'cookie', 'DB_PASS', 'name', 'user']
    JOINS = [':', ': ', '=', ' = ', ' : ', '": "', ' ', ':\n  ', ': |\n  ', ' => ', '=\\\n']
    BEFORE = ['', '  ', '- ', '-', '--', '<', '{"', 'export ', '12:', 'login --token ', '--password ', '<token>', '<secret>', 'name: ', '"name": "',
              '<token a="1"/>', '<name>password</name><value>']
    AFTER = ['', '\n', '\n\n', ' ', '; ', '", ', '/>', '</password>', '</token>', ' --user ', '\nvalue: ', '" value="', '\n  more: ']
    QUOTES = ['', '"', "'", '"""', "'''"]

    def test_what_the_rules_by_shape_hide_stays_hidden_beside_the_newer_rules(self):
        pick, hidden = random.Random(7), 0
        for _ in range(6000):
            text = ''
            for i in range(pick.randint(1, 3)):
                q = pick.choice(self.QUOTES)
                value = pick.choice(['one{0}x', 'one{0}x two{0}x', 'Bearer one{0}x', '= one{0}x', 'one{0}x<two{0}x', 'one{0}x""" two{0}x']).format(i)
                text += pick.choice(self.BEFORE) + pick.choice(self.WORDS) + pick.choice(self.JOINS) + q + value + pick.choice(['', q]) + pick.choice(self.AFTER)
            before, after = (set(re.findall(r'(?:one|two)\dx', t)) for t in (mask.by_shape(text).text, mask.mask(text)))
            self.assertLessEqual(after, before, text)
            hidden += len(before - after)
        self.assertGreater(hidden, 100)

    def test_a_label_that_a_newer_rule_also_reads_still_hides_its_line(self):
        for text in (f'-DB_PASSWORD = "{PW}"', f'run --password = {PW}', f'curl --token Bearer {PW}', f'x --secret password: {PW}',
                     f'password = """a""" + "{PW}"', f'<token>password: {PW}', f'<secret token="a"/> {PW}',
                     f'<name>password</name><value>token: x<y {PW}'):
            self.assertNotIn(PW, mask.mask(text), text)


class Ordinary(unittest.TestCase):
    def test_text_with_no_secret_comes_out_as_it_was(self):
        for text in ('name: web\nimage: app:2\nports:\n  - 80\nenv:\n  - name: MODE\n    value: fast\n',
                     '<a><user>bob</user><mode x="1">fast</mode></a>', 'passed: 12\nfailed: 0\nbypass: no\nTRAMPO_PASS_PRE_PUSH=1 git push\nkey: value\n  more',
                     'keyboard = us\nmonkey: 3\ncompass=north', 'see memory/shared/tools.md and core/scripts/test_report_issue.py',
                     'modules/planning/skills/writeAcceptance/Criteria2/Lean/Full/notes.md',
                     'run -v "$PWD:/repo" and OLDPWD=x', 'the password reset page is slow\n  it takes 4 s', 'a -----BEGIN CERTIFICATE----- line'):
            self.assertEqual(mask.mask(text), text)

    def test_a_label_inside_a_sentence_takes_only_what_is_indented_below_it(self):
        self.assertEqual(mask.mask('if not token:\n    return None\nuser = 1'), 'if not <secret>\nuser = 1')

    def test_a_label_with_its_value_takes_only_its_own_line(self):
        self.assertEqual(mask.mask('token: abc\nuser: bob'), '<secret>\nuser: bob')


class LongText(unittest.TestCase):
    def test_a_long_text_of_openings_that_never_close_is_masked_in_time(self):
        for piece in ('key="DB_PASS">', 'type="password"> x ', '<password a="', '<token:', 'token: x pwd', '"token":"abc",', '<token>a', 'password: x\n  y\n', '</token>', '<password>', '<password ', '<token1>\n', 'password:\n', 'password: |\n\n', 'password: """', '-----BEGIN ', '-----BEGIN A',
                      '-----BEGIN PRIVATE KEY----- ', 'name: password\n', 'name: "password" ', 'Ab1/', 'password: ! ', 'x token: { ', '--token ', '>password</a><b>', '1:', '- ', '\n', ' '):
            self.in_time(piece * (200_000 // len(piece)), piece)

    def test_a_long_run_after_one_opening_is_masked_in_time(self):
        for first, piece in (('<', 'token:'), ('token: !a', ' '), ('token: x ', 'pwd '), ('token: "', ' a'), ('name: token', ' '), ('</token', ' '),
                             ('password:', '\n'), ('--token "', ' a'), ('', ''.join(f'<token{i}>' for i in range(20_000)))):
            self.in_time((first + piece * (200_000 // len(piece) + 1) + 'x')[:200_000], first)

    def test_labels_each_deeper_than_the_last_before_many_empty_lines_are_masked_in_time(self):
        self.in_time(''.join(' ' * i + 'token:\n' for i in range(500)) + '\n' * 100_000, 'deeper labels')

    def in_time(self, text, name):
        if text:
            start = time.process_time()
            mask.mask(text)
            self.assertLess(time.process_time() - start, 5, name)


if __name__ == '__main__':
    unittest.main()
