import asyncio, json, os, sys, unittest
from datetime import date
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch
from config import load_config
from policy import age_range, target_groups, membership_transition

modules = {k: MagicMock() for k in ('telegram','telegram.ext','telegram.constants','telegram.error','aiosqlite','asyncpg')}
with patch.dict(sys.modules, modules):
    import bot
bot.CONFIG = cfg = load_config()
year = date.today().year
groups = [dict(g, enabled=True) for g in cfg['groups']]
adult = year - 25

class Tests(unittest.IsolatedAsyncioTestCase):
    def test_seed(self):
        self.assertEqual(22,sum(g['status']=='controlled' for g in groups))
        self.assertFalse(any(g['enabled'] for g in cfg['groups']))
        self.assertEqual([],target_groups(cfg,'ES','Burgos',adult)[1])
    def test_ranges(self):
        self.assertEqual([age_range(cfg,n)['id'] for n in (18,30,31,40,41,50,51)],['18_30','18_30','31_40','31_40','41_50','41_50','50_plus'])
    def test_spain(self):
        selected = target_groups(cfg,'ES','Burgos',adult,groups)[1]
        self.assertEqual({'territory','feed'}, {g['category'] for g in selected})
        self.assertFalse(any(g['status']!='controlled' for g in selected))
        self.assertEqual(['Burgos'],bot._record_to_dict({'coverage':'["Burgos"]'})['coverage'])
    def test_country(self):
        self.assertFalse(target_groups(cfg,'MX',None,adult,groups)[1])
        new=[dict(g,status='controlled') for g in groups if g['category'] in ('country','hispanoamerica')]
        self.assertEqual({'country','hispanoamerica'},{g['category'] for g in target_groups(cfg,'MX',None,adult,new)[1]})
    def test_transitions(self):
        old=['territory_madrid','age_18_30']
        result=membership_transition(old,['age_31_40'],cfg)
        self.assertEqual(result['age_ban'],old[1:])
        self.assertEqual(result['province_kick_unban'],old[:1])
    async def test_profile(self):
        u=NS(effective_user=NS(id=1,username=None),callback_query=AsyncMock(),effective_message=AsyncMock())
        ctx=NS(user_data={},bot=AsyncMock())
        with patch.object(bot,'save_user',AsyncMock()) as save, patch.object(bot,'get_user',AsyncMock(return_value=None)),patch.object(bot,'enabled_destinations',AsyncMock(return_value=[])):
            for age,answer in [(17,None),(18,'no'),(18,'yes'),(32,None)]:
                u.callback_query.data='country:ES'
                await bot.choose_country(u,ctx)
                u.effective_message.text=str(year-age)
                await bot.year_message(u,ctx)
                if answer:
                    self.assertFalse(ctx.user_data.get('verified'))
                    u.callback_query.data='adult18:'+answer
                    await bot.adult18(u,ctx)
                if age<18 or answer=='no':
                    self.assertEqual(save.await_args.args[-1],'minor_blocked')
                else:
                    u.callback_query.data='province:Burgos'
                    await bot.choose_province(u,ctx)
                    self.assertEqual(save.await_args.args[2:5],('ES','Burgos',year-age))
    async def test_join(self):
        for assigned in (False,True):
            row=dict(id='example',enabled=True,status='controlled')
            req=AsyncMock()
            with patch.dict(os.environ,MEMBERSHIP_ACTIONS_ENABLED='true'),patch.object(bot,'get_destination_by_chat',AsyncMock(return_value=row)),patch.object(bot,'enabled_destinations',AsyncMock(return_value=[row])),patch.object(bot,'is_assigned',AsyncMock(return_value=assigned)),patch.object(bot,'log_join_request',AsyncMock()) as log:
                await bot.join_request(NS(chat_join_request=req),None)
                self.assertEqual(req.approve.await_count,int(assigned))
                self.assertEqual(req.decline.await_count,int(not assigned))
                log.assert_awaited_once()
