from test_offline import bot, cfg, NS, AsyncMock, patch, year, unittest
import json

class Roles(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.u=NS(effective_user=NS(id=444,username='test'),effective_message=AsyncMock(),callback_query=None)
        self.c=NS(bot=AsyncMock(),user_data={})
        self.db={}
        async def save(uid,name,c,p,y,a,ids,state='active'):
            self.db[uid]=dict(country_code=c,province=p,birth_year=y,age_range=a,assigned_groups=ids,estado=state)
        links={g['id']:'https://t.me/+testonly_'+g['id'] for g in cfg['groups'] if g['category'] in ('territory','age')}
        chats={k:-100000-i for i,k in enumerate(links)}
        for p in (patch.dict(bot.os.environ,RGE_GROUP_LINKS=json.dumps(links),RGE_GROUP_CHATS=json.dumps(chats)),patch.object(bot,'ADMIN_IDS',{445}),patch.object(bot,'get_user',AsyncMock(side_effect=self.db.get)),patch.object(bot,'save_user',save),patch.object(bot,'InlineKeyboardButton',lambda label,**kw:NS(label=label,text=label,**kw)),patch.object(bot,'InlineKeyboardMarkup',lambda rows:rows)):
            p.start()
            self.addCleanup(p.stop)
        self.c.bot.get_chat_member.return_value=NS(can_restrict_members=True,status='member')
    async def age(self,n):
        self.c.user_data={'country':'ES'}
        self.u.effective_message.text=str(year-n)
        await bot.year_message(self.u,self.c)
    def buttons(self):
        out=[]
        for call in reversed(self.u.effective_message.reply_text.await_args_list):
            out.extend(r[0] for r in call.kwargs.get('reply_markup') or [] if hasattr(r[0],'url'))
            if not call.kwargs.get('disable_notification'):
                break
        return out
    async def test_admin(self):
        self.u.effective_user.id=445
        for age in (19,36,49,60):
            await self.age(age)
            self.assertEqual(len(self.buttons()),21)
        await self.age(15)
        await bot.directory(self.u,self.c)
        self.assertFalse(self.u.effective_message.reply_text.await_args.kwargs.get('reply_markup'))
        self.c.bot.ban_chat_member.assert_not_awaited()
        self.c.bot.unban_chat_member.assert_not_awaited()
    async def test_user(self):
        for age,k in [(25,'18_30'),(32,'31_40'),(50,'41_50'),(51,'50_plus')]:
            await self.age(age)
            self.assertEqual([x.url for x in self.buttons()],['https://t.me/+testonly_age_'+k])
        self.assertEqual(3,self.c.bot.ban_chat_member.await_count)
        await bot.directory(self.u,self.c)
        self.assertFalse(self.u.effective_message.reply_text.await_args.kwargs.get('reply_markup'))
    async def test_province(self):
        await self.age(31)
        for province in ('Madrid','Burgos'):
            self.c.user_data=dict(country='ES',verified=True,birth_year=year-31,province=province)
            await bot.complete(self.u,self.c)
            self.assertEqual(len(self.buttons()),2)
        self.c.bot.unban_chat_member.assert_awaited_once()
        self.c.bot.ban_chat_member.assert_not_awaited()
    async def test_no_permission(self):
        await self.age(25)
        self.c.bot.get_chat_member.return_value=NS(can_restrict_members=False)
        await self.age(40)
        self.assertEqual('18_30',self.db[444]['age_range'])
        self.assertEqual(self.buttons(),[])
    async def test_id(self):
        await bot.my_id(self.u,self.c)
        self.assertIn('444',self.u.effective_message.reply_text.await_args.args[0])
        self.assertNotIn(444,bot.ADMIN_IDS)

    async def test_general(self):
        keys = ['theme_hablar_sin_miedo','theme_conexiones_reales','theme_bears','theme_relatos','theme_retos','theme_intergeneracional','theme_decus_mensis','boys_presentacion']
        general={key:'https://t.me/+testonly_'+key for key in keys}
        with patch.dict(bot.os.environ,RGE_GENERAL_LINKS=json.dumps(general)):
            for country in ('ES','MX'):
                self.c.user_data={'country':country}
                self.u.effective_message.text=str(year-25)
                await bot.year_message(self.u,self.c)
                self.assertEqual(len(self.buttons()),9)
                self.assertTrue(set(general.values()) <= {b.url for b in self.buttons()})
                self.assertEqual(self.db[444]['assigned_groups'],['age_18_30'])
            self.c.bot.get_chat_member.return_value=NS(can_restrict_members=False)
            await self.age(42)
            self.assertEqual({b.url for b in self.buttons()},set(general.values()))
            self.u.effective_user.id=445
            await self.age(30)
            self.assertEqual(len(self.buttons()),29)
            await self.age(18)
            await bot.general_directory(self.u,self.c)
            self.assertFalse(self.u.effective_message.reply_text.await_args.kwargs.get('reply_markup'))
            for uid in (444,445):
                self.u.effective_user.id=uid
                await self.age(16)
                self.assertFalse(self.u.effective_message.reply_text.await_args.kwargs.get('reply_markup'))
                await bot.general_directory(self.u,self.c)
                self.assertFalse(self.u.effective_message.reply_text.await_args.kwargs.get('reply_markup'))

    async def test_layout(self):
        rows=bot.countries_keyboard()
        buttons=[b for row in rows for b in row]
        self.assertEqual(len(buttons),len(cfg['countries']))
        self.assertEqual(buttons[0].text,'🇪🇸 España')
        self.assertEqual(len(set(b.text[:2] for b in buttons)),len(buttons))
        with patch.dict(bot.os.environ,RGE_GENERAL_LINKS='{"theme_bears":"https://t.me/+testonly_bears"}'):
            await self.age(25)
            self.c.user_data=dict(country='ES',verified=True,birth_year=year-25,province='Burgos')
            await bot.complete(self.u,self.c)
            calls=self.u.effective_message.reply_text.await_args_list[-3:]
            for call,heading in zip(calls,['Tu provincia','Tu rango de edad','Grupos generales']):
                self.assertIn(heading,call.args[0])
                self.assertEqual(1,sum(hasattr(row[0],'url') for row in call.kwargs['reply_markup']))
            self.assertEqual(len(calls),3)
