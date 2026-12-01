export const gateView = `
<section class="view gate" v-if="tab===10">
  <header class="view-head"><h2>申报闸</h2><p class="muted">主体停用态与闸口放行记录联查 · 停用主体禁报</p></header>
  <div class="toolbar">
    <select v-model.number="selectedPeriod" @change="loadGatePage">
      <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.trade_date }} {{ p.period_code }}</option>
    </select>
    <span class="pill" :class="gateClosed ? 'pill-danger' : 'pill-ok'">{{ gateClosed ? '已关闸' : '闸口开放' }}</span>
  </div>

  <h3>机组可报名单（服务端联查主体状态）</h3>
  <table class="data-table">
    <thead><tr><th>机组</th><th>所属主体</th><th>主体状态</th><th>可报</th><th>原因</th><th>操作</th></tr></thead>
    <tbody>
      <tr v-for="r in gateEligibility" :key="r.unit_code" :class="{ 'row-blocked': !r.gate_eligible }">
        <td>{{ r.unit_code }} <span class="muted">{{ r.unit_name }}</span></td>
        <td>{{ r.owner_name || r.owner_key }}</td>
        <td><span class="pill" :class="r.owner_status === '停用' ? 'pill-danger' : 'pill-ok'">{{ r.owner_status }}</span></td>
        <td>
          <span class="gate-flag" :class="r.gate_eligible ? 'flag-ok' : 'flag-no'">
            {{ r.gate_eligible ? '可报' : '禁报' }}
          </span>
        </td>
        <td class="muted">{{ r.reason }}</td>
        <td>
          <button class="btn small" v-if="canTrade && r.gate_eligible" @click="quickAdmit(r)">过闸放行</button>
          <button class="btn small ghost" v-else disabled>停用/关闸禁报</button>
        </td>
      </tr>
    </tbody>
  </table>

  <h3>正式放行记录 gate_admissions</h3>
  <table class="data-table">
    <thead><tr><th>时间</th><th>时段</th><th>机组</th><th>段</th><th>过闸主体状态</th><th>过闸闸态</th><th>操作人</th></tr></thead>
    <tbody>
      <tr v-for="a in gateAdmissions" :key="a.id">
        <td>{{ a.admitted_at }}</td>
        <td>{{ a.period_code }}</td>
        <td>{{ a.unit_code }}</td>
        <td class="num">{{ a.segment_no }}</td>
        <td><span class="pill" :class="a.owner_status_at_admit === '停用' ? 'pill-danger' : 'pill-ok'">{{ a.owner_status_at_admit }}</span></td>
        <td>{{ a.gate_state_at_admit }}</td>
        <td>{{ a.admitted_by }}</td>
      </tr>
      <tr v-if="!gateAdmissions.length"><td colspan="7" class="muted">暂无正式放行记录</td></tr>
    </tbody>
  </table>
</section>`;
