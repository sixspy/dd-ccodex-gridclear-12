export const bidCurvesView = `
<section class="view bid-curves" v-if="tab===1">
  <header class="view-head"><h2>申报曲线</h2><p class="muted">机组分段报价与量价叠加 · 停用主体曲线禁再过闸</p></header>
  <select v-model.number="selectedPeriod" @change="loadBids"><option v-for="p in periods" :key="p.id" :value="p.id">{{p.period_code}}</option></select>
  <div class="bid-grid">
    <article v-for="g in bidGroups" :key="g.unit" class="bid-card" :class="{ 'card-blocked': g.gate_eligible === false }">
      <h3>
        {{ g.unit }} <span class="fuel">{{ g.fuel }}</span>
        <span class="gate-flag" :class="g.gate_eligible ? 'flag-ok' : 'flag-no'">
          {{ g.gate_eligible ? '可报' : '主体停用·禁报' }}
        </span>
      </h3>
      <ul class="seg-list">
        <li v-for="s in g.segments" :key="s.segment_no">
          <span class="seg-no">段{{ s.segment_no }}</span>
          <span class="price">{{ s.price_yuan_mwh }} 元/MWh</span>
          <span class="qty">{{ s.quantity_mwh }} MWh</span>
        </li>
      </ul>
      <div class="mini-bar">
        <div v-for="s in g.segments" :key="'b'+s.segment_no" class="bar-fill" :style="{width: barWidth(s.quantity_mwh)+'%'}"></div>
      </div>
    </article>
  </div>
  <form v-if="canTrade" class="bid-form" @submit.prevent="submitBid">
    <h4>闸班过闸放行（单写口）</h4>
    <p class="muted" v-if="selectedUnitBlocked">所选机组属主已停用或闸口已关，服务端将整笔拒写，正式放行表不增行。</p>
    <input v-model="bidForm.unit_code" placeholder="机组编码" :class="{ 'input-blocked': selectedUnitBlocked }"/>
    <input v-model.number="bidForm.segment_no" type="number" min="1"/>
    <input v-model.number="bidForm.price_yuan_mwh" type="number" step="0.01"/>
    <input v-model.number="bidForm.quantity_mwh" type="number" step="0.01"/>
    <button class="btn" :disabled="selectedUnitBlocked">{{ selectedUnitBlocked ? '禁报' : '提交过闸' }}</button>
  </form>
</section>`;
