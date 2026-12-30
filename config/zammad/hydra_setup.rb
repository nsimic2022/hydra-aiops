# frozen_string_literal: true

# =============================================================================
#  Zammad — Hydra's starter settings (run by the service zammad-hydra-setup)
# =============================================================================
#  Run with "rails r" after zammad-init, before Zammad's web and background parts start.
#  Safe to repeat on every start: it only creates what is missing and never overwrites what an
#  admin has changed in Zammad (except the password of Hydra's own account, kept in step with
#  secrets/zammad_hydra_password).
#
#  What it creates:
#    * the first admin  admin@<HYDRA_DOMAIN>  (password: secrets/zammad_admin_password)
#    * Hydra's account  hydra@<HYDRA_DOMAIN>  (agent; the portal opens tickets with it)
#    * the system customer monitoring@<HYDRA_DOMAIN> in the organization "Internal"
#    * groups NOC, L1, L2, L3
#    * organization fields "Contract" (24/7, business hours, license only, none) and
#      "Customer gets AI summary"
#    * calendars "24/7" and "Business hours" (Mon-Fri 08:00-16:00, ZAMMAD_TIMEZONE)
#    * SLAs per contract (first response / solution times; admins change them in Zammad)
#    * the overview "Hydra incidents" (open tickets opened by Hydra)
#    * outgoing mail through Hydra's SMTP settings, if they are set
#
#  Every part is separate: one that fails is logged and the rest still runs, and the script
#  always ends with exit code 0, so Zammad itself always starts.
# =============================================================================

def hydra_log(msg)
  puts "[hydra-setup] #{msg}"
  $stdout.flush
end

def hydra_secret(name)
  File.read("/run/secrets/#{name}").strip
rescue StandardError
  ''
end

def hydra_step(name)
  yield
  hydra_log("#{name}: ok")
rescue StandardError => e
  hydra_log("#{name}: FAILED #{e.class}: #{e.message.to_s[0, 300]}")
end

DOMAIN = ENV.fetch('HYDRA_DOMAIN', 'hydra.example.lan')
TIMEZONE = ENV.fetch('ZAMMAD_TIMEZONE', 'Europe/Belgrade')
GROUPS = {
  'NOC' => 'Network Operations Center: every incident from Hydra lands here first',
  'L1' => 'First level support',
  'L2' => 'Second level support (Hydra AI reports go to this level too)',
  'L3' => 'Third level support / specialists'
}.freeze
CONTRACTS = {
  '24x7' => 'Maintenance 24/7',
  'business_hours' => 'Maintenance, business hours',
  'license_only' => 'License only (inform the customer)',
  'none' => 'No contract'
}.freeze

UserInfo.current_user_id = 1

hydra_step('basic settings') do
  Setting.set('fqdn', "zammad.#{DOMAIN}")
  Setting.set('http_type', 'https')
  Setting.set('timezone_default', TIMEZONE)
  Setting.set('api_password_access', true)
  Setting.set('product_name', 'Hydra NOC') if Setting.get('product_name').to_s.in?(['', 'Zammad Helpdesk'])
end

hydra_step('groups NOC, L1, L2, L3') do
  GROUPS.each do |name, note|
    Group.find_by(name: name) || Group.create!(name: name, note: note, active: true)
  end
end

hydra_step('first admin') do
  email = "admin@#{DOMAIN}"
  admin = User.find_by(email: email)
  if admin.nil? || ENV['HYDRA_RESET_ADMIN_PASSWORD'] == 'yes'
    password = hydra_secret('zammad_admin_password')
    raise 'secrets/zammad_admin_password is empty' if password.empty?

    if admin.nil?
      User.create!(login: email, email: email, firstname: 'Hydra', lastname: 'Admin', password: password,
                   active: true, roles: Role.where(name: %w[Admin Agent]))
    else
      # "hydra zammad admin": the password from secrets/ again (also unlocks the account)
      admin.update!(password: password, active: true, login_failed: 0)
      hydra_log("  admin password reset to secrets/zammad_admin_password")
    end
  end
  Setting.set('system_init_done', true)
end

hydra_step("Hydra's account") do
  email = "hydra@#{DOMAIN}"
  password = hydra_secret('zammad_hydra_password')
  raise 'secrets/zammad_hydra_password is empty' if password.empty?

  user = User.find_by(email: email) ||
         User.create!(login: email, email: email, firstname: 'Hydra', lastname: 'AIOps', password: password,
                      active: true, roles: Role.where(name: %w[Agent]))
  user.update!(password: password, active: true)
  GROUPS.each_key do |name|
    group = Group.find_by(name: name)
    user.group_names_access_map = user.group_names_access_map.merge(name => ['full']) if group
  end
  user.save!
end

hydra_step('organization "Internal" and the system customer') do
  org = Organization.find_by(name: 'Internal') || Organization.create!(name: 'Internal', active: true,
                                                                        note: 'Hydra: alerts without a customer')
  email = "monitoring@#{DOMAIN}"
  User.find_by(email: email) ||
    User.create!(login: email, email: email, firstname: 'Hydra', lastname: 'Monitoring', active: true,
                 organization_id: org.id, roles: Role.where(name: %w[Customer]))
end

hydra_step('organization fields "Contract" and "Customer gets AI summary"') do
  changed = false
  unless ObjectManager::Attribute.get(object: 'Organization', name: 'hydra_contract')
    ObjectManager::Attribute.add(
      object: 'Organization', name: 'hydra_contract', display: 'Contract', data_type: 'select',
      data_option: { options: CONTRACTS, default: 'none', null: true, nulloption: false, maxlength: 255,
                     translate: false },
      active: true, editable: true, position: 1500,
      screens: { create: { '-all-' => { shown: true, required: false } },
                 edit: { '-all-' => { shown: true, required: false } },
                 view: { '-all-' => { shown: true } } },
      created_by_id: 1, updated_by_id: 1
    )
    changed = true
  end
  unless ObjectManager::Attribute.get(object: 'Organization', name: 'hydra_customer_summary')
    ObjectManager::Attribute.add(
      object: 'Organization', name: 'hydra_customer_summary', display: 'Customer gets AI summary',
      data_type: 'boolean',
      data_option: { options: { true: 'yes', false: 'no' }, default: false, null: true, translate: false },
      active: true, editable: true, position: 1510,
      screens: { create: { '-all-' => { shown: true, required: false } },
                 edit: { '-all-' => { shown: true, required: false } },
                 view: { '-all-' => { shown: true } } },
      created_by_id: 1, updated_by_id: 1
    )
    changed = true
  end
  ObjectManager::Attribute.migration_execute if changed
end

def hydra_hours(days, from, to)
  %w[mon tue wed thu fri sat sun].index_with do |d|
    { 'active' => days.include?(d), 'timeframes' => [[from, to]] }
  end
end

hydra_step('calendars "24/7" and "Business hours"') do
  Calendar.find_by(name: '24/7') ||
    Calendar.create!(name: '24/7', timezone: TIMEZONE, default: false,
                     business_hours: hydra_hours(%w[mon tue wed thu fri sat sun], '00:00', '23:59'),
                     public_holidays: {})
  Calendar.find_by(name: 'Business hours') ||
    Calendar.create!(name: 'Business hours', timezone: TIMEZONE, default: false,
                     business_hours: hydra_hours(%w[mon tue wed thu fri], '08:00', '16:00'),
                     public_holidays: {})
end

hydra_step('SLAs per contract') do
  [
    ['Hydra: maintenance 24/7', '24x7', '24/7', 15, 240],
    ['Hydra: maintenance business hours', 'business_hours', 'Business hours', 60, 480]
  ].each do |name, contract, calendar, first_response, solution|
    next if Sla.find_by(name: name)

    Sla.create!(name: name, calendar_id: Calendar.find_by!(name: calendar).id,
                first_response_time: first_response, solution_time: solution,
                condition: { 'organization.hydra_contract' => { 'operator' => 'is', 'value' => [contract] } })
  end
end

hydra_step('overview "Hydra incidents"') do
  next if Overview.find_by(link: 'hydra_incidents')

  Overview.create!(
    name: 'Hydra incidents', link: 'hydra_incidents', prio: 1010, active: true,
    role_ids: Role.where(name: %w[Agent]).pluck(:id),
    condition: {
      'ticket.state_id' => { 'operator' => 'is', 'value' => Ticket::State.by_category(:open).pluck(:id) },
      'ticket.tags' => { 'operator' => 'contains one', 'value' => 'hydra' }
    },
    order: { 'by' => 'created_at', 'direction' => 'DESC' },
    view: { 'd' => %w[title customer group priority escalation_at created_at],
            's' => %w[title customer group priority escalation_at created_at],
            'm' => %w[number title customer group priority escalation_at created_at],
            'view_mode_default' => 's' }
  )
end

hydra_step('outgoing mail (Hydra SMTP settings)') do
  host = ENV.fetch('SMTP_HOST', '')
  if host.empty?
    hydra_log('  SMTP_HOST is empty: Zammad keeps its own mail settings')
  else
    channel = Channel.where(area: 'Email::Notification', active: true).first
    if channel && channel.options.dig('outbound', 'options', 'host').to_s != host
      port = ENV.fetch('SMTP_PORT', '587').to_i
      channel.options = {
        'outbound' => {
          'adapter' => 'smtp',
          'options' => { 'host' => host, 'port' => port, 'user' => ENV.fetch('SMTP_USER', ''),
                         'password' => hydra_secret('smtp_password'),
                         'ssl' => ENV.fetch('SMTP_ENCRYPTION', 'TLS').casecmp('SSL').zero?,
                         'ssl_verify' => true }
        }
      }
      channel.save!
      sender = ENV.fetch('MAIL_FROM', '')
      Setting.set('notification_sender', "Hydra NOC <#{sender}>") unless sender.empty?
    end
  end
end

hydra_log('done')
exit 0
