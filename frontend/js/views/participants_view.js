export const participantsView = `
<section class="view participants" v-if="tab===7">
  <header class="view-head"><h2>市场主体</h2><p class="muted">发电、购电与在册状态 · 停用后其机组禁再过申报闸</p></header>
  <table class="data-table">
    <thead><tr><th>编码</th><th>名称</th><th>类别</th><th>状态</th><th v-if="canDispatch">停用操作</th></tr></thead>
    <tbody>
      <tr v-for="p in participantRows" :key="p.id" :class="{ 'row-blocked': p.status === '停用' }">
        <td>{{ p.participant_key }}</td><td>{{ p.participant_name }}</td>
        <td><span class="pill cat">{{ p.category }}</span></td>
        <td><span class="pill" :class="p.status === '停用' ? 'pill-danger' : 'pill-ok'">{{ p.status }}</span></td>
        <td v-if="canDispatch">
          <button class="btn small danger" v-if="p.status !== '停用'"
                  @click="deactivateSubject(p.participant_key)">停用主体</button>
          <span v-else class="muted">已停用 · 闸口禁报</span>
        </td>
      </tr>
    </tbody>
  </table>
</section>`;
